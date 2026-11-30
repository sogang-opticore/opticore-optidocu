"""Owner review of source-grounded A2 warnings. Never promotes an unverified claim."""
import re

from .a2 import _drawing_requests_review
from .state import now


# A human can clear a dimension callout. Free-form drawing notes stay open:
# failure to recognize an imperative is insufficient evidence of a reference.
_MEASURE = r"(?:Ø|⌀|R)?\s*[+-]?\d+(?:\.\d+)?(?:\s*±\s*\d+(?:\.\d+)?)?\s*(?:mm|cm|μm|°)?"
_CALLOUT = re.compile(rf"(?:(?:참고치|참고\s*치수|REF[.])\s*[:：]?\s*)?{_MEASURE}[.]?", re.I)
_COORDINATE = re.compile(rf"[xyz]\s*(?:mm|cm|μm)?\s*:\s*(?:{_MEASURE}|[—–-])", re.I)


def _dimension_callout(text):
    if _CALLOUT.fullmatch(text):
        return True
    cells = [cell.strip() for cell in text.split("·")]
    # The full row must describe a named feature followed only by coordinates
    # and optionally a numeric dimension. Never suppress free-text instructions.
    return (len(cells) >= 3 and re.fullmatch(r"특성:\s*[A-Za-z0-9_-]{1,32}(?:면)?", cells[0])
            and any(_COORDINATE.fullmatch(cell) for cell in cells[1:])
            and all(_COORDINATE.fullmatch(cell) or re.fullmatch(rf"(?:요구|치수):\s*{_MEASURE}", cell)
                    for cell in cells[1:]))


def review_options(warning, sources, requirements):
    if warning.get("reason") != "a2_pending_review":
        return None
    source = sources.get(warning.get("chunk_id"))
    proposed = warning.get("proposed_citation")
    quote = proposed.get("quote") if isinstance(proposed, dict) else None
    if not source or not isinstance(quote, str) or not quote.strip() or quote not in source["text"]:
        return None
    chunk = source["chunk_id"]
    # Only offer a disposition with the complete source row in view. An arbitrary
    # short substring may omit the very obligation which triggered the warning.
    whole_row = quote == source["text"] or quote.strip() in {line.strip() for line in source["text"].splitlines()}
    request = warning.get("review_request")
    self_request = request is None or (
        isinstance(request, dict) and isinstance(request.get("quote"), str)
        and isinstance(request.get("source_id"), str)
        and request["source_id"] == proposed.get("source_id") and request["quote"] == quote
    )
    covered = []
    if whole_row and self_request:
        for row in requirements:
            if not row.get("response_required", row.get("kind") not in {"drawing_identity", "source_condition"}):
                continue
            candidate = warning.get("text")
            if not isinstance(candidate, str) or not candidate.strip() or candidate not in row["text"] or quote not in row["text"]:
                continue
            if any(c["chunk_id"] == chunk and quote in c["quote"] for c in row["citations"]):
                covered.append(row["requirement_id"])
    # A known link to a customer request must survive even if the drawing itself looks informational.
    linked = any(c.get("chunk_id") == chunk and c.get("quote") and
                 (quote in c["quote"] or c["quote"] in quote)
                 for r in requirements for key in ("drawing_conditions", "drawing_review_references")
                 for c in r.get(key, []))
    reference = (source.get("is_drawing") and quote == source["text"].strip() and _dimension_callout(quote) and self_request
                 and not linked and not _drawing_requests_review(source["text"]))
    return {"citation": {"chunk_id": chunk, "quote": quote, "filename": source.get("filename", ""),
                         "origins": source.get("origins", [])},
            "covered_by": covered, "drawing_reference": bool(reference)}


def resolve(state, data, actor):
    index = data["warning_index"]  # Scoped by the workflow revision, checked atomically by WorkflowStore.
    if index >= len(state["warnings"]):
        raise ValueError("지정한 원문 경고가 없습니다.")
    warning = state["warnings"][index]
    options = review_options(warning, {s["chunk_id"]: s for s in state["sources"]}, state["requirements"])
    if not options:
        raise ValueError("현재 RFQ 원문에서 검토 대기의 인용 구간을 확인해야 합니다.")
    requirement_id = data.get("requirement_id")
    if data["decision"] == "covered":
        if requirement_id not in options["covered_by"]:
            raise ValueError("같은 출처의 인용과 해당 구절을 본문에 보존한 요구를 선택하세요.")
    elif not options["drawing_reference"] or requirement_id is not None:
        raise ValueError("고객 검토 요청에 연결되지 않은 도면 기재만 참고로 판정할 수 있습니다.")
    state.setdefault("a2_reviews", []).append({
        "decision": data["decision"], "requirement_id": requirement_id, "rationale": data["rationale"],
        "actor": actor, "at": now(), "revision": state["revision"] + 1,
        "warning": warning, "citation": options["citation"],
    })
    state["warnings"].pop(index)
