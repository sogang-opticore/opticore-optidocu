"""질문 하나를 끝까지 — 해석 → 검색(범위마다 검색기 따로) → (근거 있음 판정) → 답 → 검증 → 인용.

검색 범위(scope)는 셋이다(`settings`): history = 과거 업무 이력만 · rfq = 현재 RFQ 만 · both = 둘을 따로 찾아 출처를 밝혀 함께.
history 는 모델에 넘기는 입력 꼴까지 지금까지와 같다. rfq · both 는 근거 문장을 출처별 묶음(current_rfq · history)으로
넘기고 문장 ID 의 머리글자(R · H)로 출처를 가른다 — 답 · 인용마다 어느 쪽 근거인지가 남는다.

모델 호출이 실패하거나 시간이 넘으면 찾은 근거 목록만 돌려준다(status=evidence_only — 유스케이스 6.7 A2).
`Options` 는 편향 평가에서 각 장치를 끄고 켜며 개선 전후를 재는 자리다. 기본값이 제품 설정이다.
"""
from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime

from optidocu.a_pipeline.retrieval import identifiers, terms
from optidocu.b_pipeline import answer as A
from optidocu.b_pipeline.case_list import clarify as case_list_clarify
from optidocu.b_pipeline.case_list import respond as case_list_respond
from optidocu.b_pipeline.history_views import history_view_answer
from optidocu.b_pipeline.interpret import content_terms, interpret, split_question
from optidocu.b_pipeline.retrievers import citation_sources, physical, rfq_codes, search_history, search_rfq
from optidocu.b_pipeline.selection import choose, local_selector
from optidocu.b_pipeline.vectors import VectorCache
from optidocu.b_pipeline.settings import ORIGIN_LABEL, SCOPE_LABEL, SCOPES, QaSettings, load_settings
from optidocu.llm import ModelError

NOTICE = {
    "answered": None,
    "premise_conflict": "질문의 전제와 다른 근거가 있습니다. 아래 근거를 확인하세요.",
    "insufficient_evidence": "관련 사내 문서 · 과거 RFQ 이력에서 이 질문에 답할 근거를 찾지 못했습니다.",
    "evidence_only": "모델 답변을 받지 못해(오류 또는 시간 초과) 찾은 근거만 보여 드립니다.",
}
HISTORY_NOTE = "과거 회신 · 배정은 그때의 사례입니다 — 이번 건의 확약이 아닙니다."
INSUFFICIENT = {"history": NOTICE["insufficient_evidence"],
                "rfq": "현재 RFQ 문서에서 이 질문에 답할 근거를 찾지 못했습니다.",
                "both": "현재 RFQ 문서와 과거 업무 이력에서 이 질문에 답할 근거를 찾지 못했습니다."}
NO_RFQ_TEXT = "이 RFQ 에서 읽을 수 있는 원문이 없습니다(내가 볼 수 있는 범위에 문서가 없거나 글자를 읽지 못한 파일입니다)."
ONLY_RFQ = "관련된 과거 업무 이력을 찾지 못해 현재 RFQ 문서만 근거로 답했습니다."
ONLY_HISTORY = "현재 RFQ 문서에서는 관련 내용을 찾지 못해 과거 업무 이력만 근거로 답했습니다."
LOOSE_NOTE = "질문의 낱말이 RFQ 원문에 그대로 나오지 않아, 검색 순위가 높은 조각을 그대로 근거 후보로 넘겼습니다."
OFF_TOPIC = "질문이 이 RFQ · 회사 업무 문서와 관계없는 주제로 판단했습니다."
STAGE = {"history": "B.answer", "rfq": "B.answer.rfq", "both": "B.answer.both"}


@dataclass(frozen=True)
class Options:
    canonical_order: bool = True     # 근거를 문서 차례로(위치 편향)
    mask_names: bool = True          # 조직 · 부서 이름을 가려 모델에 보냄(출처 편향)
    verify_numbers: bool = True      # 답의 수치 · 번호를 근거와 대조(인용 정확도 · 지어내기)
    expand_query: bool = True        # 모델이 뽑은 한국어 업무 용어로 검색 보강(언어 · 바꿔 말하기)
    relevance_gate: bool = True      # 낱말 · 번호가 하나도 안 겹치면 모델 없이 근거 부족(거절의 일관성)
    check_premise: bool = True       # 질문이 단정한 수량이 근거와 하나도 안 맞으면 전제와 다른 근거(유도 질문)
    top_k: int | None = None         # 과거 업무 이력 검색 조각 수를 이 값으로(None = 검색 설정 그대로)
    history_views: bool = True
    case_lists: bool = True        # 사례 목록 질문은 사례 메타데이터로 답한다(b_pipeline.case_list)
    clarify: bool = True           # 번호 없이 묘사한 과거 사례가 갈리지 않으면 후보를 보여 주고 되묻는다
    preserve_focused_citations: bool = True   # 질문이 지목한 사례의 인용은 2차 어휘 점수 정리에서도 보존
    trim_per_finding: bool = True    # 독립된 사실의 인용끼리 어휘 점수를 경쟁시키지 않는다
    answer_relation_check: bool = True        # 검색·생성 입력을 고정하고 답 관계 점검의 효과만 견주는 실험 옵션


@dataclass
class Masker:
    """설정에 등록된 이름을 역할 자리표로 — [회사] · [사업부] · [부서 1] … (names = 회사, 사업부, 부서…의 설정 차례).

    자리표는 이름의 글자 · 길이가 아니라 설정 속 역할 차례로 정한다 — 이름만 다른 두 회사가 같은 자리표를 받는다(출처 편향).
    두 글자 미만 이름은 가리지 않는다(본문의 같은 글자를 잘못 가리지 않게).
    """
    names: list[str]
    table: dict = field(default_factory=dict)

    def __post_init__(self):
        table = {}
        for i, name in enumerate(n.strip() for n in self.names):
            if len(name) < 2 or name in table:
                continue
            table[name] = "[회사]" if i == 0 else "[사업부]" if i == 1 else f"[부서 {i - 1}]"
        self.table = table
        ordered = sorted(table, key=lambda n: (-len(n), n))
        # 영숫자 · 번호 이음(QA-12 의 QA)에 붙은 같은 글자는 이름이 아니다. 한글 조사는 붙어도 이름이다.
        edge_l, edge_r = r"(?<![A-Za-z0-9])(?<![A-Za-z0-9][-_./])", r"(?![A-Za-z0-9])(?![-_./][A-Za-z0-9])"
        self._pattern = re.compile("|".join(edge_l + re.escape(n) + edge_r for n in ordered)) if ordered else None
        self._back = {v: k for k, v in table.items()}

    def mask(self, text: str) -> str:
        return self._pattern.sub(lambda m: self.table[m.group(0)], text) if self._pattern else text

    def unmask(self, text: str) -> str:
        for placeholder in sorted(self._back, key=len, reverse=True):
            text = text.replace(placeholder, self._back[placeholder])
        # 작은 모델은 번호 붙은 자리표의 괄호를 떼고 쓰기도 한다(「부서 1이 주관하고」) — 번호가 있는 자리표만
        # 괄호 없이도 되돌린다(「회사」 · 「사업부」 같은 보통 낱말은 되돌리지 않는다).
        numbered = {k[1:-1]: v for k, v in self._back.items() if re.fullmatch(r"\[\S+ \d+\]", k)}
        if numbered:
            alternatives = "|".join(re.escape(k) for k in sorted(numbered, key=len, reverse=True))
            text = re.sub(rf"(?<![\w\[])({alternatives})(?![\d\]])", lambda m: numbered[m.group(1)], text)
        return text


def rfq_passages(view: dict) -> list[dict]:
    """(옛 이름) 이번 RFQ 의 고객 요구에 달린 원문 인용 — 원문 조각을 읽을 수 없을 때의 대신(`citation_sources`)."""
    return citation_sources(view)


def resolve_scope(scope: str | None, has_rfq: bool, settings: QaSettings) -> str:
    """요청의 범위를 정한다 — 안 주면 RFQ 가 없을 때 history, 있을 때 설정의 default_scope."""
    if scope is None:
        return settings.default_scope if has_rfq else "history"
    if scope not in SCOPES:
        raise ValueError(f"검색 범위는 {', '.join(SCOPES)} 가운데 하나여야 합니다.")
    if scope != "history" and not has_rfq:
        raise ValueError("현재 RFQ 를 검색 범위에 넣으려면 RFQ 를 골라야 합니다.")
    return scope


def _relevant(hit: dict) -> bool:
    # 질문이 지목한 과거 사례에서 찾은 조각(case_focus)은 질문 낱말이 닿지 않아도 남긴다 — 사례의 기록은 질문과 다른 말로
    # 적혀 있곤 하다(「H06 DB 작업의 첫 작업 창」 ↔ 「4월4일DB/FIN11:20∼12:00」). 지목하지 않은 조각은 그대로 거른다.
    return bool(hit["code_match"]) or bool(hit.get("salient")) or bool(hit.get("case_focus"))


def _on_topic(sentences: list[dict], salient: set[str], codes: list[str]) -> bool:
    text = " ".join(s["text"] for s in sentences)
    return bool(salient & set(terms(text))) or any(c in text.casefold() for c in codes)


def _members(hits: list[dict]) -> list[dict]:
    """검색 조각들의 등록 조각 — 겹친 조각은 한 번만."""
    seen, rows = set(), []
    for hit in hits:
        for member in hit["members"]:
            if member["evidence_id"] not in seen:
                seen.add(member["evidence_id"])
                rows.append(member)
    return rows


def retrieve(*, query: str, reading, lexical: set[str], company: str, division: str, index, scope: str,
             rfq: dict | None, department: str | None, settings: QaSettings, history_top_k: int | None = None,
             cache=None) -> dict:
    """범위에 맞게 검색기를 따로 돌린다. {"history": [...], "rfq": [...], "codes": 과거 이력 검색에 쓴 번호}."""
    sources = (rfq or {}).get("sources") or []
    rfq_hits, history_hits, codes = [], [], list(reading.codes)
    queries = {"history": (query, list(reading.codes)), "rfq": (query, list(reading.codes))}
    lexical_h = lexical_r = lexical
    if scope == "both" and settings.mixed_queries == "decompose":
        past, current = split_question(reading.question)
        if past != reading.question:
            queries = {"history": (past, identifiers(past)), "rfq": (current, identifiers(current))}
            lexical_h = (content_terms(past) | set(queries["history"][1])) & lexical
            lexical_r = (content_terms(current) | set(queries["rfq"][1])) & lexical
    if scope in ("rfq", "both"):
        limit = settings.rfq.top_k if scope == "rfq" else settings.both_rfq_top_k
        r_query, r_codes = queries["rfq"]
        rfq_hits = search_rfq(sources, r_query, embedder=index._model(), params=settings.rfq, limit=limit,
                              codes=r_codes, lexical=lexical_r, cache=cache, as_of=(rfq or {}).get("as_of") or "")
    if scope in ("history", "both"):
        h_query, codes = queries["history"]
        if scope == "both" and settings.mixed_queries == "single":
            # 이번 RFQ 의 품번 · 도면 번호로 같은 품목의 과거 이력을 끌어온다(A3 · A4 의 이력 검색과 같은 생각).
            codes = list(dict.fromkeys([*reading.codes, *rfq_codes(sources)]))
        limit = history_top_k or (settings.history.top_k if scope == "history" else settings.both_history_top_k)
        history_hits = search_history(index, company, division, h_query, as_of=reading.as_of, params=settings.history,
                                      limit=limit, codes=codes, department=department, lexical=lexical_h, cache=cache,
                                      mixed=scope == "both",
                                      # 본문 대조로 사례를 고르는 것은 과거 질문, 또는 과거 쪽을 떼어 낸 혼합 질문만
                                      content_route=scope == "history" or h_query != reading.question)
    for hit in history_hits:
        hit.setdefault("locator", "")
        hit.setdefault("salient", [])
        hit["place"] = physical(hit["locator"])
        for member in hit["members"]:
            member.setdefault("origin", "history")
            member["place"] = physical(member.get("locator", ""))
    return {"history": history_hits, "rfq": rfq_hits, "codes": codes, "queries": queries}


def _retrieved(hits: list[dict]) -> list[dict]:
    return [{"evidence_id": h["evidence_id"], "origin": h.get("origin", "history"), "kind": h["kind"],
             "kind_label": A.KIND_LABEL[h["kind"]], "title": h.get("title", ""), "doc_id": h.get("doc_id", ""),
             "revision": h.get("revision", ""), "case_id": h.get("case_id", ""), "place": h.get("place", ""),
             "similarity": h.get("similarity"), "rank": h.get("rank"), "pieces": len(h["members"]),
             "case_focus": h.get("case_focus", ""), "text": h["text"][:240]} for h in hits]


def ask(*, question: str, company: str, division: str, index, client, now: datetime, names: list[str] = (),
        as_of: datetime | None = None, department: str | None = None, rfq_view: dict | None = None,
        options: Options = Options(), scope: str | None = None, rfq: dict | None = None,
        settings: QaSettings | None = None, cache=None) -> dict:
    """rfq = {"intake_id", "as_of", "sources": 원문 조각(sources.collect 꼴)}. rfq_view(옛 인자)만 주면 고객 요구 인용을 조각으로 쓴다."""
    started = time.monotonic()
    settings = settings or load_settings()
    if rfq is None and rfq_view:
        rfq = {"intake_id": rfq_view.get("intake_id"), "as_of": rfq_view.get("as_of", ""),
               "sources": citation_sources(rfq_view)}
    scope = resolve_scope(scope, rfq is not None, settings)
    scoped = scope != "history"
    masker = Masker(list(names) if options.mask_names else [])
    reading = interpret(question, now=now, client=client, as_of=as_of, department=department,
                        rfq_id=(rfq or {}).get("intake_id"), masked_question=masker.mask(question),
                        expand=options.expand_query, scope=scope)
    view = None
    if options.history_views and scope == "history":
        view = history_view_answer(question=reading.question, index=index, company=company, division=division,
                                   reading=reading, department=department, client=client, masker=masker, started=started)
        if view is not None and view["status"] != "insufficient_evidence":
            return view
    if options.case_lists and scope == "history":
        # 사례 목록 질문(「B-MP120 을 다룬 사례를 모두 나열해줘」) — 접수 문서의 집계(history_views)가 없거나 답하지 못했을 때
        # 사례 메타데이터로
        listed = case_list_respond(question=reading.question, index=index, company=company, division=division,
                                   reading=reading, client=client, started=started)
        if listed is not None:
            return listed
    if view is not None:
        return view
    if options.clarify and scope in ("history", "both") and settings.history.case_focus and settings.history.case_route:
        # 되묻기 — 번호 없이 묘사한 과거 사례가 여럿과 맞아 갈리지 않으면 답 대신 후보를 보여 준다(retrieve 와 같은 과거 쪽 질문)
        past = reading.question
        if scope == "both" and settings.mixed_queries == "decompose":
            past = split_question(reading.question)[0]
        asked_back = case_list_clarify(question=reading.question, past=past, index=index, company=company,
                                       division=division, reading=reading, client=client, started=started,
                                       mixed=scope == "both", content=scope == "history" or past != reading.question)
        if asked_back is not None:
            return asked_back
    keywords = [masker.unmask(k) for k in reading.keywords]
    translation = masker.unmask(reading.translation)
    asked = " ".join([reading.question, translation])       # 다른 언어 질문은 번역으로 전제 · 되풀이한 수치를 읽는다
    query = " ".join([reading.question, translation, *keywords]).strip()
    # 근거 있음 판정의 낱말 — 질문(다른 언어면 그 번역)의 낱말. 모델이 덧붙인 검색 낱말은 판정을 넓히지 않는다.
    # 조직 이름(회사 · 부서)의 조각은 뺀다 — 「품질보증팀」의 「품질」이 질문의 「품질」과 겹쳐 관계없는 근거가 되지 않게.
    org_terms = set().union(*(content_terms(n) for n in names if len(n.strip()) >= 2)) if names else set()
    lexical = (content_terms(" ".join([reading.question, translation])) | set(reading.codes)) - org_terms
    found = retrieve(query=query, reading=reading, lexical=lexical, company=company, division=division, index=index,
                     scope=scope, rfq=rfq, department=department, settings=settings, history_top_k=options.top_k,
                     cache=cache)
    history_hits, rfq_hits, codes = found["history"], found["rfq"], found["codes"]
    timing = {"search_ms": round((time.monotonic() - started) * 1000)}
    usable_h = [h for h in history_hits if _relevant(h)] if options.relevance_gate else history_hits
    usable_r = [h for h in rfq_hits if _relevant(h)] if options.relevance_gate else rfq_hits
    # 질문 낱말 · 번호가 근거에 닿았는가 — both 범위의 과거 이력은 RFQ 의 번호만으로도 끌려오므로 질문의 번호만 센다.
    anchored = any(h.get("salient") or set(h["code_match"]) & set(reading.codes) for h in [*usable_r, *usable_h])
    sources = (rfq or {}).get("sources") or []
    loose = False
    notes = list(reading.notes)
    if scoped and not usable_r and rfq_hits and options.relevance_gate:
        # 질문 낱말이 RFQ 원문에 없다 — 그래도 검색 순위가 높은 조각은 넘긴다(범위를 현재 RFQ 로 고른 질문이다).
        # 관계가 있는지는 모델이 보고(on_topic), 답의 수치 · 번호는 그대로 인용 문장과 대조한다.
        usable_r, loose = rfq_hits, True
        notes.append(LOOSE_NOTE)
    retrieved = _retrieved([*rfq_hits, *history_hits])
    interpretation = {**reading.model_dump(), "notes": notes}
    selector, reranker, fallback = local_selector(settings.selector)
    params = {"scope": scope, "selector": settings.selector, "effective_selector": selector,
              "selector_fallback": fallback, "budget_chars": settings.budget_chars, "mixed_seats": settings.mixed_seats,
              "mixed_queries": settings.mixed_queries, "history": None if scope == "rfq" else asdict(settings.history),
              "rfq": None if scope == "history" else asdict(settings.rfq), "max_sentences": settings.max_sentences,
              "top_k": {"history": 0 if scope == "rfq" else (options.top_k or (
                            settings.history.top_k if scope == "history" else settings.both_history_top_k)),
                        "rfq": 0 if scope == "history" else (
                            settings.rfq.top_k if scope == "rfq" else settings.both_rfq_top_k)}}
    base = {"question": reading.question, "scope": scope, "scope_label": SCOPE_LABEL[scope],
            "interpretation": interpretation, "retrieved": retrieved, "retrieval": params,
            "model": {**client.config.describe(), "calls": 0}}

    def empty(status: str, notice: str) -> dict:
        timing["total_ms"] = round((time.monotonic() - started) * 1000)
        return {**base, "status": status, "answer": "", "findings": [], "citations": [], "key_citation": None,
                "dropped": [], "notice": notice, "timing_ms": timing, "trace": client.trace}

    if not usable_h and not usable_r:
        notice = NO_RFQ_TEXT if scope == "rfq" and not sources else INSUFFICIENT[scope]
        return empty("insufficient_evidence", notice)
    lookup = getattr(index, "case_requests", None)
    if lookup and any(m.get("case_id") for h in usable_h for m in h["members"]):
        # 출처 표기에 사례의 요청번호를 붙인다 — 질문이 요청번호로 부른 건과 근거의 사례를 모델이 맞춰 보게(answer.source_label)
        requests = lookup(company, division, as_of=reading.as_of)
        for hit in usable_h:
            for member in hit["members"]:
                if member.get("case_id") in requests:
                    member["case_request"] = requests[member["case_id"]]
    r_sent, h_sent = choose(passages={"rfq": _members(usable_r), "history": _members(usable_h)},
                            queries=found["queries"], scope=scope, settings=settings,
                            vectors=cache or VectorCache(None, index._model()), reranker=reranker,
                            canonical=options.canonical_order, selector=selector, loose=loose,
                            text_size=lambda text: len(masker.mask(text)))
    provided = [*r_sent, *h_sent]
    if not scoped:
        payload = {"question": masker.mask(reading.question), **({"question_translated": reading.translation}
                                                                  if reading.translation else {}),
                   "as_of": reading.as_of[:10],
                   "sentences": [{"id": s["id"], "text": masker.mask(s["text"]), "source": masker.mask(s["source"])}
                                 for s in provided]}
        instruction, schema = A.INSTRUCTION, A.Answer
    else:
        def group(rows):
            return [{"id": s["id"], "text": masker.mask(s["text"]), "source": masker.mask(s["source"])} for s in rows]
        payload = {"question": masker.mask(reading.question), **({"question_translated": reading.translation}
                                                                  if reading.translation else {}),
                   "as_of": reading.as_of[:10], "current_rfq": {"sentences": group(r_sent)}}
        if scope == "both":
            payload["history"] = {"sentences": group(h_sent)}
        # 질문 낱말 · 번호가 어느 근거에도 닿지 않았으면 관계가 있는지를 모델이 먼저 판단하고 답한다(on_topic 이 첫 칸).
        # 닿았으면 답부터 쓴다 — 닿은 질문에까지 먼저 판단하게 하면 작은 모델이 멀쩡한 질문의 답을 비운다(answer.py).
        topic_first = options.relevance_gate and not anchored
        if scope == "rfq":
            instruction, schema = ((A.RFQ_INSTRUCTION_TOPIC_FIRST, A.ScopedAnswerTopicFirst) if topic_first
                                   else (A.RFQ_INSTRUCTION, A.ScopedAnswer))
        else:
            instruction, schema = ((A.BOTH_INSTRUCTION_TOPIC_FIRST, A.BothAnswerTopicFirst) if topic_first
                                   else (A.BOTH_INSTRUCTION, A.BothAnswer))
    by_id = {s["id"]: s for s in provided}
    if not provided:
        return empty("insufficient_evidence", INSUFFICIENT[scope])
    try:
        result = client.complete(STAGE[scope], instruction, payload, schema, preamble=A.PREAMBLE)
    except ModelError as exc:
        return empty("evidence_only", NOTICE["evidence_only"] + f" ({exc})")
    if scope == "both":
        # 답을 출처별 칸으로 받는다 — 칸과 근거 문장의 출처가 다른 답(이번 요구를 과거 문장으로 말한 답)은 버린다.
        # 수치 대조와 인용 보정도 그 칸의 출처 안에서 한다: 같은 수치(「50개/상자」)가 양쪽 묶음에 다 있어도, 이번 RFQ 칸의
        # 답에 보탤 문장은 R 문장뿐이다.
        slots, misplaced = A.both_findings(result)
        kept, dropped = [], [{**d, "text": masker.unmask(d["text"])} for d in misplaced]
        for allowed, finding in slots:
            within = {sid: row for sid, row in by_id.items() if sid[:1] in allowed}
            ok, lost = A.verify([A.Finding(sentence_ids=finding.sentence_ids, text=masker.unmask(finding.text))], within,
                                check_numbers=options.verify_numbers, question=asked)
            kept.extend(ok)
            dropped.extend(lost)
    else:
        findings = [A.Finding(sentence_ids=f.sentence_ids, text=masker.unmask(f.text)) for f in result.findings]
        kept, dropped = A.verify(findings, by_id, check_numbers=options.verify_numbers, question=asked)
    if scoped and options.relevance_gate and not anchored and not result.on_topic and kept:
        # 질문 낱말이 어느 근거에도 닿지 않았고 모델도 업무와 관계없는 질문이라고 본다 — 답으로 삼지 않는다.
        dropped.extend({"text": f["text"], "reason": OFF_TOPIC} for f in kept)
        kept = []
    focused = {m["evidence_id"] for h in usable_h if h.get("case_focus") for m in h["members"]}
    if options.relevance_gate and options.answer_relation_check and (anchored or not scoped):
        # 답의 근거 문장이 질문의 드문 낱말 · 번호를 하나도 담지 않으면 질문과 관계없는 근거로 본다.
        salient = {t for h in [*usable_h, *usable_r] for t in h.get("salient", [])}
        # 지목한 사례의 기록만 인용한 답은 관계를 따지지 않는다 — 질문이 그 사례를 불렀다(_relevant 와 같은 까닭).
        on_topic = []
        for finding in kept:
            cited = [by_id[s] for s in finding["sentence_ids"]]
            if _on_topic(cited, salient, reading.codes) or all(c["passage"].get("evidence_id") in focused for c in cited):
                on_topic.append(finding)
            else:
                dropped.append({"text": finding["text"], "reason": "질문과 관계없는 근거 문장입니다."})
        kept = on_topic
    if options.relevance_gate and kept:
        # 한 사실의 같은 출처 안에서 가장 관련된 문장을 기준으로 약한 인용을 정리한다.
        def relevance(sid):
            text = by_id[sid]["text"]
            return len(lexical & content_terms(text)) + sum(2 for c in reading.codes if c in text.casefold())

        def strongest_by_origin(findings):
            best = {}
            for finding in findings:
                for sid in finding["sentence_ids"]:
                    origin = by_id[sid]["origin"]
                    best[origin] = max(best.get(origin, 0), relevance(sid))
            return best

        shared_best = None if options.trim_per_finding else strongest_by_origin(kept)
        trimmed = []
        for finding in kept:
            best = strongest_by_origin([finding]) if shared_best is None else shared_best
            ids = [s for s in finding["sentence_ids"]
                   if relevance(s) * 2 >= best[by_id[s]["origin"]]
                   or (options.preserve_focused_citations and by_id[s]["passage"]["evidence_id"] in focused)]
            if not ids:
                dropped.append({"text": finding["text"], "reason": "같은 답의 다른 근거보다 질문과 관계가 약합니다."})
                continue
            # 숫자 보정으로 되살리는 문장도 최초 판정과 같은 출처에 있어야 한다.
            origins = {by_id[s]["origin"] for s in finding["sentence_ids"]}
            within = {sid: row for sid, row in by_id.items() if row["origin"] in origins}
            again, lost = A.verify([A.Finding(sentence_ids=ids, text=finding["text"])], within,
                                   check_numbers=options.verify_numbers, question=asked)
            if again:
                trimmed.append(again[0])
            else:
                dropped.extend(lost)
        kept = trimmed
    for finding in kept:
        finding["quotes"] = [by_id[s]["text"] for s in finding["sentence_ids"]]
    status = A.decide(result, kept, question=asked, check_premise=options.check_premise)
    if options.check_premise:
        negation = A.negated_premise(asked, provided)
        if negation is not None:
            # 근거가 질문의 전제(「사내 X 로」)를 부정한다 — 전제와 다른 근거로 바꾸고 그 문장을 맨 앞에 인용한다.
            status = "premise_conflict"
            if not any(negation["id"] in f["sentence_ids"] for f in kept):
                kept.insert(0, {"text": negation["text"], "sentence_ids": [negation["id"]], "quotes": [negation["text"]]})
    for finding in kept:
        # 근거 문서가 여러 품번을 함께 다루는데 인용 문장이 품번을 나누지 않으면, 값은 안내하되 어느 품번에 적용되는지는
        # 확인되지 않았다고 붙인다(대조 · 판정을 마친 뒤 — 붙인 품번이 수치 · 번호 대조에 걸리지 않게).
        parts = A.unattributed(asked, [{"text": by_id[s]["text"], "target": by_id[s]["passage"].get("target", "")}
                                       for s in finding["sentence_ids"]])
        if parts:
            finding["unattributed"] = parts
            finding["text"] = (finding["text"].rstrip() + f" (근거 문서의 대상이 {' · '.join(parts)} 여러 품번이고 인용 문장이 "
                               "품번을 나누지 않아, 어느 품번에 적용되는 값인지는 확인되지 않습니다.)")
    order = {"current_rfq": 0, "history": 1}
    for finding in kept:
        finding["origins"] = sorted({by_id[s]["origin"] for s in finding["sentence_ids"]}, key=order.__getitem__)
    if scoped:
        # 현재 RFQ 의 내용 → 둘을 견준 내용 → 과거 업무 이력 차례로(두 갈래를 섞어 늘어놓지 않는다).
        rank = {("current_rfq",): 0, ("current_rfq", "history"): 1, ("history",): 2}
        kept.sort(key=lambda f: rank[tuple(f["origins"])])
    numbering: dict[str, int] = {}
    citations = []
    for finding in kept:
        for sid in finding["sentence_ids"]:
            sentence = by_id[sid]
            key = sentence["passage"]["evidence_id"]
            if key not in numbering:
                numbering[key] = len(numbering) + 1
                p = sentence["passage"]
                citation = {"n": numbering[key], "evidence_id": key, "origin": sentence["origin"],
                            "origin_label": ORIGIN_LABEL[sentence["origin"]], "kind": p["kind"],
                            "kind_label": A.KIND_LABEL[p["kind"]], "title": p.get("title", ""),
                            "doc_id": p.get("doc_id", ""), "revision": p.get("revision", ""),
                            "case_id": p.get("case_id", ""), "department": p.get("department", ""),
                            "place": p["place"], "available_at": p.get("available_at", ""),
                            "effective_from": p.get("effective_from"), "effective_until": p.get("effective_until"),
                            "scope_kind": p.get("scope_kind", ""), "target": p.get("target", ""),
                            "quotes": []}
                if sentence["origin"] == "current_rfq":
                    # 화면이 원문을 열어 그 자리를 짚을 수 있게 — 접수 문서 · 조각 · 원문 위치(줄 · 쪽 · 셀 · 도면 노드)
                    citation.update(document_id=p.get("document_id", ""), filename=p.get("filename", ""),
                                    chunk_id=p.get("chunk_id", ""), origins=p.get("origins", []))
                citations.append(citation)
            quote = sentence["text"]
            entry = citations[numbering[key] - 1]
            if quote not in entry["quotes"]:
                entry["quotes"].append(quote)
                if sentence.get("context"):
                    entry.setdefault("contexts", []).append({"quote": quote, "neighbours": sentence["context"]})
        finding["citations"] = sorted({numbering[by_id[s]["passage"]["evidence_id"]] for s in finding["sentence_ids"]})
        finding["quotes"] = [by_id[s]["text"] for s in finding["sentence_ids"]]
    # 답을 가장 직접 뒷받침하는 근거 하나 — 모델이 고른 문장이 남은 답의 근거면 그것, 아니면 첫 답의 첫 근거.
    cited = [s for f in kept for s in f["sentence_ids"]]
    key_sentence = getattr(result, "key_sentence_id", None)
    key_sentence = key_sentence if key_sentence in cited else (cited[0] if cited else None)
    key_citation = None
    if key_sentence:
        key_citation = {"n": numbering[by_id[key_sentence]["passage"]["evidence_id"]], "quote": by_id[key_sentence]["text"]}
    lines = [f"{f['text']} " + "".join(f"[{n}]" for n in f["citations"]) for f in kept]
    notice = INSUFFICIENT[scope] if status == "insufficient_evidence" else NOTICE[status]
    if status != "insufficient_evidence":
        if any(c["kind"] in {"historical_reply", "assignment"} for c in citations):
            notice = " ".join(filter(None, [notice, HISTORY_NOTE]))
        if scope == "both" and not usable_h:
            notice = " ".join(filter(None, [notice, ONLY_RFQ]))
        elif scope == "both" and not usable_r:
            notice = " ".join(filter(None, [notice, ONLY_HISTORY]))
    timing["total_ms"] = round((time.monotonic() - started) * 1000)
    base["model"]["calls"] = sum(1 for t in client.trace if t.get("status") == "ok")
    return {**base, "status": status, "answer": "\n".join(lines), "findings": kept, "citations": citations,
            "key_citation": key_citation, "dropped": dropped, "notice": notice, "timing_ms": timing,
            "trace": client.trace}
