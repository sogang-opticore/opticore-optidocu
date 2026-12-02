"""사례 목록 질문 — 「B-MP120 을 다룬 과거 사례를 모두 나열해줘」 「고객 C 의 3월 접수 사례는?」(NUM5 기록 #40).

사례 메타데이터(case_routing.metadata)에서 조건(대표 품번 · 판, 고객, 달)에 맞는 사례를 모두 고른다. 모델을 부르지 않는다 —
목록은 빠짐없이 · 지어내지 않고 내야 하므로 메타데이터 그대로 쓰고, 사례마다 그 근거(품번이 나온 등록 조각)를 인용한다.
사례를 번호로 부른 질문 · 한 사례의 내용(얼마 · 어떻게 · 왜)을 묻는 질문은 여기로 오지 않는다(보통 질의응답).
"""
from __future__ import annotations

import re

from optidocu.b_pipeline.case_routing import MONTH, metadata, parts

_LIST = re.compile(r"나열|목록|리스트|전부|모두|전체|모든\s*(?:과거\s*)?(?:사례|건)|어떤\s*(?:것|게|건|사례|과거)|어느\s*사례|무슨\s*사례"
                   r"|몇\s*건|몇건|사례\s*(?:이름|번호)|사례(?:들)?(?:을|를|은|는|이|가)?\s*(?:알려|보여|찾아|정리)|건(?:들)?은\s*\??\s*$")
_ABOUT_CASES = re.compile(r"사례|건(?:들)?(?:은|을|를|이|가|\s|$)|이력")
_DETAIL = re.compile(r"얼마|어떻게|왜|무엇을|뭘|몇\s*(?:개|분|일|원|장|상자|회)|언제(?!\s*접수)")
_NAMED = re.compile(r"(?<![A-Za-z0-9])(?:H\d{2}|REQ-[A-Z]+-\d{4}-\d{4})(?![A-Za-z0-9])", re.I)
# 「고객 C」 「C 고객」 「C사」 「B 부품」 — 품번(B-MP120)의 머리 글자는 아니다
_CUSTOMER = re.compile(r"(?:고객(?:사)?\s*([A-Z])(?![A-Za-z0-9-]))|(?<![A-Za-z0-9-])([A-Z])\s*(?:사|고객|부품)(?![A-Za-z])")


def is_case_list(question: str) -> bool:
    return bool(_LIST.search(question) and _ABOUT_CASES.search(question) and not _NAMED.search(question)
                and not _DETAIL.search(question))


def conditions(question: str) -> dict:
    return {"parts": parts(question),
            "customers": {a or b for a, b in _CUSTOMER.findall(question)},
            "months": {int(m) for m in MONTH.findall(question)},
            "intake": "접수" in question}


def matches(meta: dict, cond: dict) -> bool:
    if cond["parts"]:
        names = {p for p, _ in meta["main_parts"]}
        if not all(p in names and (not r or (p, r) in meta["main_parts"]) for p, r in cond["parts"]):
            return False
    if cond["customers"] and meta["customer"] not in cond["customers"]:
        return False
    if cond["months"]:
        # 「3월에 접수한」은 사례의 첫 문서 달, 그 밖(「4월에 진행한」)은 사례 기간의 어느 달
        if (meta["first"] not in cond["months"]) if cond["intake"] else not (cond["months"] & meta["months"]):
            return False
    return True


def evidence(meta: dict, documents: list[dict], cond: dict) -> dict | None:
    """사례의 근거 조각 하나 — 조건의 품번(없으면 대표 품번)이 나온 조각, 없으면 첫 문서의 첫 조각."""
    wanted = [p for p, _ in cond["parts"]] or [p for p, _ in meta["main_parts"]]
    for doc in documents:
        for chunk in doc.get("chunks") or ():
            if any(p in chunk["text"] or p in (doc.get("target") or "") for p in wanted):
                return {**chunk, "doc": doc}
    first = documents[0] if documents else None
    return {**first["chunks"][0], "doc": first} if first and first.get("chunks") else None


def answer(question: str, documents: dict[str, list[dict]], requests: dict[str, str] | None = None) -> dict | None:
    """조건에 맞는 사례 목록 — {"cases": [...], "lines": [...], "evidence": [...], "conditions": …}. 조건이 하나도 없으면 None."""
    cond = conditions(question)
    if not (cond["parts"] or cond["customers"] or cond["months"]):
        return None
    metas = metadata(documents, requests)
    picked = sorted(c for c, m in metas.items() if matches(m, cond))
    lines, cited = [], []
    for case in picked:
        m = metas[case]
        main = ", ".join(f"{p} {r}".strip() for p, r in sorted(m["main_parts"])) or "품번 미확인"
        period = " ~ ".join(x for x in dict.fromkeys(m["period"]) if x)
        when = (f", 접수 {m['intake']}" if m["intake"] else
                f", 접수 문서 없음 — 첫 문서 날짜 기준 {m['period'][0]}" if cond["months"] and cond["intake"] else "")
        lines.append(f"사례 {case}" + (f"(요청번호 {m['request']})" if m["request"] else "") +
                     f" — {main}" + (f", 고객 {m['customer']}" if m["customer"] else "") + (f", {period}" if period else "") + when)
        cited.append(evidence(m, documents[case], cond))
    return {"cases": picked, "lines": lines, "evidence": cited, "conditions": cond}


def respond(*, question: str, index, company: str, division: str, reading, client, started: float) -> dict | None:
    """질의응답 응답 형식(service.ask 와 같은 칸)으로 — 사례 목록 질문이 아니거나 조건이 없으면 None."""
    import time

    from optidocu.b_pipeline.answer import KIND_LABEL, source_label
    from optidocu.b_pipeline.settings import ORIGIN_LABEL, SCOPE_LABEL

    if not is_case_list(question) or not hasattr(index, "case_documents"):
        return None
    documents = index.case_documents(company, division, as_of=reading.as_of)
    requests = index.case_requests(company, division, as_of=reading.as_of) if hasattr(index, "case_requests") else {}
    listed = answer(question, documents, requests)
    if listed is None:
        return None
    scope = "history"
    citations, findings = [], []
    for n, (case, line, chunk) in enumerate(zip(listed["cases"], listed["lines"], listed["evidence"]), 1):
        doc = chunk["doc"] if chunk else {}
        passage = {"kind": doc.get("kind", "historical_reply"), "doc_id": doc.get("doc_id", ""), "title": doc.get("title", ""),
                   "revision": doc.get("revision", ""), "case_id": case, "case_request": requests.get(case),
                   "department": doc.get("department", "")}
        citations.append({"n": n, "evidence_id": (chunk or {}).get("evidence_id", ""), "origin": scope,
                          "origin_label": ORIGIN_LABEL[scope], "kind": passage["kind"],
                          "kind_label": KIND_LABEL.get(passage["kind"], passage["kind"]), "case_id": case,
                          "doc_id": passage["doc_id"], "revision": passage["revision"], "department": passage["department"],
                          "title": doc.get("title", ""), "place": doc.get("source", ""), "source": source_label(passage),
                          "available_at": (doc.get("date") or "")[:10], "quotes": [(chunk or {}).get("text", "")[:240]]})
        findings.append({"text": line, "citations": [n], "origins": [scope], "sentence_ids": [],
                         "quotes": citations[-1]["quotes"]})
    count = len(listed["cases"])
    status = "answered" if count else "insufficient_evidence"
    notice = ("등록된 과거 문서로 만든 사례 메타데이터(대표 품번 · 고객 · 문서 날짜)의 목록입니다. 열람 가능한 문서만 셉니다."
              if count else "등록된 과거 문서에서 조건에 맞는 사례를 찾지 못했습니다.")
    head = f"조건에 맞는 과거 사례는 {count}건입니다." if count else ""
    timing = round((time.monotonic() - started) * 1000)
    return {"question": reading.question, "scope": scope, "scope_label": SCOPE_LABEL[scope],
            "interpretation": reading.model_dump(), "retrieval": {"scope": scope, "case_list": True},
            "retrieved": [{k: c[k] for k in ("evidence_id", "origin", "kind", "kind_label", "case_id", "doc_id", "revision",
                                             "title", "place")} | {"similarity": None, "text": c["quotes"][0]}
                          for c in citations],
            "model": {**client.config.describe(), "calls": 0}, "status": status, "notice": notice,
            "findings": findings, "citations": citations, "dropped": [],
            "answer": "\n".join([head, *(f["text"] + f" [{f['citations'][0]}]" for f in findings)]).strip(),
            "key_citation": {"n": 1, "quote": citations[0]["quotes"][0]} if citations else None,
            "trace": client.trace, "timing_ms": {"search_ms": timing, "total_ms": timing}}


def clarify(*, question: str, past: str, index, company: str, division: str, reading, client, started: float,
            mixed: bool, content: bool) -> dict | None:
    """되묻기 — 질문이 번호 없이 묘사한 과거 사례가 여럿과 맞아 갈리지 않으면, 답 대신 후보를 보여 주고 되묻는다.
    후보마다 사례 번호를 넣은 다시 묻기 문장(question)을 준다 — 화면에서 고르면 그 사례로 답한다(NUM5 기록 #41)."""
    import time

    from optidocu.b_pipeline.answer import KIND_LABEL, source_label
    from optidocu.b_pipeline.case_routing import ambiguous
    from optidocu.b_pipeline.settings import ORIGIN_LABEL, SCOPE_LABEL

    if not hasattr(index, "case_documents") or index.named_cases(company, division, past, as_of=reading.as_of):
        return None
    documents = index.case_documents(company, division, as_of=reading.as_of)
    cases = ambiguous(past, documents, mixed=mixed, content=content)
    if not cases:
        return None
    requests = index.case_requests(company, division, as_of=reading.as_of) if hasattr(index, "case_requests") else {}
    metas = metadata({c: documents[c] for c in cases}, requests)
    cond = conditions(past)
    candidates, citations = [], []
    for n, case in enumerate(cases, 1):
        m = metas[case]
        main = ", ".join(f"{p} {r}".strip() for p, r in sorted(m["main_parts"])) or "품번 미확인"
        when = f"접수 {m['intake']}" if m["intake"] else (" ~ ".join(x for x in dict.fromkeys(m["period"]) if x) or "")
        label = (f"사례 {case}" + (f"(요청번호 {m['request']})" if m["request"] else "") + f" — {main}"
                 + (f", 고객 {m['customer']}" if m["customer"] else "") + (f", {when}" if when else ""))
        named = f"{case}" + (f"({m['request']})" if m["request"] else "")
        candidates.append({"case_id": case, "request": m["request"], "label": label,
                           "question": f"{named} 건 — {question}"})
        chunk = evidence(m, documents[case], cond)
        doc = chunk["doc"] if chunk else {}
        passage = {"kind": doc.get("kind", "historical_reply"), "doc_id": doc.get("doc_id", ""), "title": doc.get("title", ""),
                   "revision": doc.get("revision", ""), "case_id": case, "case_request": requests.get(case),
                   "department": doc.get("department", "")}
        citations.append({"n": n, "evidence_id": (chunk or {}).get("evidence_id", ""), "origin": "history",
                          "origin_label": ORIGIN_LABEL["history"], "kind": passage["kind"],
                          "kind_label": KIND_LABEL.get(passage["kind"], passage["kind"]), "case_id": case,
                          "doc_id": passage["doc_id"], "revision": passage["revision"], "department": passage["department"],
                          "title": doc.get("title", ""), "place": doc.get("source", ""), "source": source_label(passage),
                          "available_at": (doc.get("date") or "")[:10], "quotes": [(chunk or {}).get("text", "")[:240]]})
    timing = round((time.monotonic() - started) * 1000)
    answer = "\n".join(["질문에 맞는 과거 사례가 여럿이라 어느 건인지 확인이 필요합니다.",
                         *(f"{i}) {c['label']} [{i}]" for i, c in enumerate(candidates, 1)),
                         "사례 번호를 넣어(예: 「" + candidates[0]["case_id"] + " 건에서 …」) 다시 물어 주세요."])
    return {"question": reading.question, "scope": reading.scope, "scope_label": SCOPE_LABEL[reading.scope],
            "interpretation": reading.model_dump(), "retrieval": {"clarify": True},
            "retrieved": [{k: c[k] for k in ("evidence_id", "origin", "kind", "kind_label", "case_id", "doc_id", "revision",
                                             "title", "place")} | {"similarity": None, "text": c["quotes"][0]}
                          for c in citations],
            "model": {**client.config.describe(), "calls": 0}, "status": "needs_clarification",
            "notice": "질문이 가리킨 과거 사례를 하나로 정하지 못했습니다. 후보를 골라 다시 물으면 그 사례에서 찾아 답합니다.",
            "findings": [], "citations": citations, "dropped": [], "answer": answer, "candidates": candidates,
            "key_citation": None, "trace": client.trace, "timing_ms": {"search_ms": timing, "total_ms": timing}}
