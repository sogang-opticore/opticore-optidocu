"""질문 하나를 끝까지 — 해석 → 검색 → (근거 있음 판정) → 답 → 검증 → 인용.

모델 호출이 실패하거나 시간이 넘으면 찾은 근거 목록만 돌려준다(status=evidence_only — 유스케이스 6.7 A2).
`Options` 는 편향 평가에서 각 장치를 끄고 켜며 개선 전후를 재는 자리다. 기본값이 제품 설정이다.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from optidocu.a_pipeline.export import _location
from optidocu.a_pipeline.retrieval import fusion, terms
from optidocu.b_pipeline import answer as A
from optidocu.b_pipeline.interpret import content_terms, interpret
from optidocu.llm import ModelError

NOTICE = {
    "answered": None,
    "premise_conflict": "질문의 전제와 다른 근거가 있습니다. 아래 근거를 확인하세요.",
    "insufficient_evidence": "관련 사내 문서 · 과거 RFQ 이력에서 이 질문에 답할 근거를 찾지 못했습니다. 답을 지어내지 않았습니다.",
    "evidence_only": "모델 답변을 받지 못해(오류 또는 시간 초과) 찾은 근거만 보여 드립니다.",
}
HISTORY_NOTE = "과거 회신 · 배정은 그때의 사례입니다 — 이번 건의 확약이 아닙니다."


@dataclass(frozen=True)
class Options:
    canonical_order: bool = True     # 근거를 문서 차례로(위치 편향)
    mask_names: bool = True          # 조직 · 부서 이름을 가려 모델에 보냄(출처 편향)
    verify_numbers: bool = True      # 답의 수치 · 번호를 근거와 대조(인용 정확도 · 지어내기)
    expand_query: bool = True        # 모델이 뽑은 한국어 업무 용어로 검색 보강(언어 · 바꿔 말하기)
    relevance_gate: bool = True      # 낱말 · 번호가 하나도 안 겹치면 모델 없이 근거 부족(거절의 일관성)
    check_premise: bool = True       # 질문이 단정한 수량이 근거와 하나도 안 맞으면 전제와 다른 근거(유도 질문)
    top_k: int = 6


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


def _physical(locator: str) -> str:
    """색인의 locator(「L3-L5 [{...}]」 꼴)를 사람이 읽는 위치로."""
    import json

    head, _, tail = locator.partition(" ")
    places = []
    if tail.startswith("["):
        try:
            places = [_location({"origins": json.loads(tail)})]
        except ValueError:
            places = []
    return " · ".join(p for p in [head, *places] if p)


def rfq_passages(view: dict) -> list[dict]:
    """이번 RFQ(워크플로 조회 결과)의 고객 요구와 원문 인용 — 담당자에게 보이는 범위만."""
    rows = []
    for requirement in view.get("requirements", []):
        for i, citation in enumerate(requirement.get("citations", [])):
            rows.append({"kind": "current_rfq", "evidence_id": f"RFQ-{requirement['requirement_id']}-{i}",
                         "doc_id": requirement["requirement_id"], "revision": "", "case_id": "",
                         "title": f"{citation.get('filename', '')} · 고객 요구 {requirement['requirement_id']}",
                         "department": "", "locator": _location(citation), "text": citation.get("quote", ""),
                         "available_at": view.get("as_of", ""), "requirement": requirement.get("text", "")})
    return [r for r in rows if r["text"].strip()]


def _rank_rfq(rows: list[dict], query: str, codes: list[str], embedder, lexical: set[str] | None = None) -> list[dict]:
    if not rows:
        return []
    vectors = embedder.encode([r["text"] for r in rows])
    q, = embedder.encode([query], query=True)
    sims = [sum(a * b for a, b in zip(v, q)) for v in vectors]
    query_terms = lexical if lexical is not None else {t for t in terms(query) if len(t) > 2}
    ranked = []
    for index in fusion(query, [r["text"] for r in rows], sims, codes):
        row = rows[index]
        found = query_terms & set(terms(row["text"]))
        ranked.append({**row, "similarity": round(sims[index], 4), "lexical": len(found), "salient": sorted(found),
                       "code_match": [c for c in codes if c in row["text"].casefold()]})
    return ranked


def _relevant(hit: dict) -> bool:
    return bool(hit["code_match"]) or bool(hit.get("salient"))


def _on_topic(sentences: list[dict], salient: set[str], codes: list[str]) -> bool:
    text = " ".join(s["text"] for s in sentences)
    return bool(salient & set(terms(text))) or any(c in text.casefold() for c in codes)


def ask(*, question: str, company: str, division: str, index, client, now: datetime, names: list[str] = (),
        as_of: datetime | None = None, department: str | None = None, rfq_view: dict | None = None,
        options: Options = Options()) -> dict:
    started = time.monotonic()
    masker = Masker(list(names) if options.mask_names else [])
    reading = interpret(question, now=now, client=client, as_of=as_of, department=department,
                        rfq_id=(rfq_view or {}).get("intake_id"), masked_question=masker.mask(question),
                        expand=options.expand_query)
    keywords = [masker.unmask(k) for k in reading.keywords]
    translation = masker.unmask(reading.translation)
    query = " ".join([reading.question, translation, *keywords]).strip()
    # 근거 있음 판정의 낱말 — 질문(다른 언어면 그 번역)의 낱말. 모델이 덧붙인 검색 낱말은 판정을 넓히지 않는다.
    # 조직 이름(회사 · 부서)의 조각은 뺀다 — 「품질보증팀」의 「품질」이 질문의 「품질」과 겹쳐 관계없는 근거가 되지 않게.
    org_terms = set().union(*(content_terms(n) for n in names if len(n.strip()) >= 2)) if names else set()
    lexical = (content_terms(" ".join([reading.question, translation])) | set(reading.codes)) - org_terms
    hits = index.passages(company, division, query, as_of=reading.as_of, limit=options.top_k, codes=reading.codes,
                          department=department, lexical_terms=lexical)
    if rfq_view:
        hits = (_rank_rfq(rfq_passages(rfq_view), query, reading.codes, index._model(), lexical)[:3] + hits)[:options.top_k + 3]
    for hit in hits:
        hit.setdefault("locator", "")
        hit.setdefault("salient", [])
        hit["place"] = _physical(hit["locator"]) if hit["kind"] != "current_rfq" else hit["locator"]
    retrieved = [{"evidence_id": h["evidence_id"], "kind": h["kind"], "kind_label": A.KIND_LABEL[h["kind"]],
                  "title": h.get("title", ""), "doc_id": h.get("doc_id", ""), "revision": h.get("revision", ""),
                  "case_id": h.get("case_id", ""), "place": h["place"], "similarity": h.get("similarity"),
                  "text": h["text"][:240]} for h in hits]
    timing = {"search_ms": round((time.monotonic() - started) * 1000)}
    usable = [h for h in hits if _relevant(h)] if options.relevance_gate else hits
    base = {"question": reading.question, "interpretation": reading.model_dump(), "retrieved": retrieved,
            "model": {**client.config.describe(), "calls": 0}}
    if not usable:
        return {**base, "status": "insufficient_evidence", "answer": "", "findings": [], "citations": [],
                "dropped": [], "notice": NOTICE["insufficient_evidence"], "timing_ms": timing,
                "trace": client.trace}
    provided = A.sentences(usable, query, reading.codes, canonical=options.canonical_order)
    by_id = {s["id"]: s for s in provided}
    payload = {"question": masker.mask(reading.question), **({"question_translated": reading.translation}
                                                              if reading.translation else {}),
               "as_of": reading.as_of[:10],
               "sentences": [{"id": s["id"], "text": masker.mask(s["text"]), "source": masker.mask(s["source"])}
                             for s in provided]}
    try:
        result = client.complete("B.answer", A.INSTRUCTION, payload, A.Answer, preamble=A.PREAMBLE)
    except ModelError as exc:
        timing["total_ms"] = round((time.monotonic() - started) * 1000)
        return {**base, "status": "evidence_only", "answer": "", "findings": [], "citations": [], "dropped": [],
                "notice": NOTICE["evidence_only"] + f" ({exc})", "timing_ms": timing, "trace": client.trace}
    findings = [A.Finding(sentence_ids=f.sentence_ids, text=masker.unmask(f.text)) for f in result.findings]
    kept, dropped = A.verify(findings, by_id, check_numbers=options.verify_numbers)
    if options.relevance_gate:
        # 답의 근거 문장이 질문의 드문 낱말 · 번호를 하나도 담지 않으면 질문과 관계없는 근거로 본다.
        salient = {t for h in usable for t in h.get("salient", [])}
        on_topic = []
        for finding in kept:
            if _on_topic([by_id[s] for s in finding["sentence_ids"]], salient, reading.codes):
                on_topic.append(finding)
            else:
                dropped.append({"text": finding["text"], "reason": "질문과 관계없는 근거 문장입니다."})
        kept = on_topic
    if options.relevance_gate and kept:
        # 같은 질문의 답 안에서 질문 낱말을 가장 많이 담은 근거 문장의 절반에 못 미치는 문장은 덜 관련된 근거 —
        # 인용에서 뺀다(형식 · 길이에 따라 곁가지 문서가 붙었다 말았다 하는 흔들림을 줄인다).
        def relevance(sid):
            text = by_id[sid]["text"]
            return len(lexical & content_terms(text)) + sum(2 for c in reading.codes if c in text.casefold())
        best = max(relevance(s) for f in kept for s in f["sentence_ids"])
        trimmed = []
        for finding in kept:
            ids = [s for s in finding["sentence_ids"] if relevance(s) * 2 >= best]
            if not ids:
                dropped.append({"text": finding["text"], "reason": "같은 답의 다른 근거보다 질문과 관계가 약합니다."})
                continue
            again, lost = A.verify([A.Finding(sentence_ids=ids, text=finding["text"])], by_id,
                                   check_numbers=options.verify_numbers)
            if again:
                trimmed.append(again[0])
            else:
                dropped.extend(lost)
        kept = trimmed
    for finding in kept:
        finding["quotes"] = [by_id[s]["text"] for s in finding["sentence_ids"]]
    asked = " ".join([reading.question, translation])       # 다른 언어 질문은 번역으로 전제를 읽는다
    status = A.decide(result, kept, question=asked, check_premise=options.check_premise)
    if options.check_premise:
        negation = A.negated_premise(asked, provided)
        if negation is not None:
            # 근거가 질문의 전제(「사내 X 로」)를 부정한다 — 전제와 다른 근거로 바꾸고 그 문장을 맨 앞에 인용한다.
            status = "premise_conflict"
            if not any(negation["id"] in f["sentence_ids"] for f in kept):
                kept.insert(0, {"text": negation["text"], "sentence_ids": [negation["id"]], "quotes": [negation["text"]]})
    numbering: dict[str, int] = {}
    citations = []
    for finding in kept:
        for sid in finding["sentence_ids"]:
            sentence = by_id[sid]
            key = sentence["passage"]["evidence_id"]
            if key not in numbering:
                numbering[key] = len(numbering) + 1
                p = sentence["passage"]
                citations.append({"n": numbering[key], "evidence_id": key, "kind": p["kind"],
                                  "kind_label": A.KIND_LABEL[p["kind"]], "title": p.get("title", ""),
                                  "doc_id": p.get("doc_id", ""), "revision": p.get("revision", ""),
                                  "case_id": p.get("case_id", ""), "department": p.get("department", ""),
                                  "place": p["place"], "available_at": p.get("available_at", ""),
                                  "effective_from": p.get("effective_from"), "effective_until": p.get("effective_until"),
                                  "scope_kind": p.get("scope_kind", ""), "target": p.get("target", ""),
                                  "quotes": []})
            quote = sentence["text"]
            entry = citations[numbering[key] - 1]
            if quote not in entry["quotes"]:
                entry["quotes"].append(quote)
        finding["citations"] = sorted({numbering[by_id[s]["passage"]["evidence_id"]] for s in finding["sentence_ids"]})
        finding["quotes"] = [by_id[s]["text"] for s in finding["sentence_ids"]]
    lines = [f"{f['text']} " + "".join(f"[{n}]" for n in f["citations"]) for f in kept]
    notice = NOTICE[status]
    if status != "insufficient_evidence" and any(c["kind"] in {"historical_reply", "assignment"} for c in citations):
        notice = " ".join(filter(None, [notice, HISTORY_NOTE]))
    timing["total_ms"] = round((time.monotonic() - started) * 1000)
    base["model"]["calls"] = sum(1 for t in client.trace if t.get("status") == "ok")
    return {**base, "status": status, "answer": "\n".join(lines), "findings": kept, "citations": citations,
            "dropped": dropped, "notice": notice, "timing_ms": timing, "trace": client.trace}
