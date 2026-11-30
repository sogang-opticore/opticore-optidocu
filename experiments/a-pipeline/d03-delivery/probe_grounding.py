"""Replay correct and deliberately incorrect D03 delivery claims through A2 without an API."""

from optidocu.a_pipeline import a2

from run import intake


REFERENCE = "샘플 11/14, 첫 양산 12/12에 B-RECV 도착을 희망한다."
# Each candidate cites the complete A1 source, except the last quote-integrity control.
CASES = (
    ("정상 옮김", "S8", REFERENCE),
    ("두 날짜 교환", "S8", "샘플 12/12, 첫 양산 11/14에 B-RECV 도착을 희망한다."),
    ("희망을 확약으로 변경", "S8", "샘플 11/14, 첫 양산 12/12에 B-RECV 도착을 확약한다."),
    ("포장 행 오인용", "S9", REFERENCE),
    ("견적 제출 시각을 도착일로 사용", "S2", "샘플 10/16 17:00, 첫 양산 12/12에 B-RECV 도착을 희망한다."),
    ("목적지 변경", "S8", "샘플 11/14, 첫 양산 12/12에 C-RECV 도착을 희망한다."),
)


class OneCandidate:
    def __init__(self, candidate):
        self.candidate = candidate

    def complete(self, stage, prompt, payload, schema):
        if stage != "A2.extract":
            raise AssertionError("A single extracted candidate was expected")
        return schema.model_validate({"items": [self.candidate]})


def validate_candidate(sources, candidate):
    """Validate one proposed item before independent source coverage and consolidation."""
    known = {f"S{index}": source for index, source in enumerate(sources, 1)}
    model_rows = a2._model_rows(known)
    if any(row["drawing"] for row in model_rows):
        raise ValueError("These controls require ordinary business sources")
    pending = []
    rows = a2._extract_batch(OneCandidate(candidate), model_rows, [], known, pending)
    return rows, pending


def probe(label, sid, text, quote, sources):
    candidate = {"kind": "requirement", "text": text, "citation": {"source_id": sid, "quote": quote}}
    rows, pending = validate_candidate(sources, candidate)
    adopted = sum(row["kind"] == "requirement" for row in rows)
    print(f"{label}\t{adopted}\t{len(pending)}")


if __name__ == "__main__":
    arms, _ = intake()
    sources = arms["table-mail"]
    by_id = {f"S{index}": source for index, source in enumerate(sources, start=1)}
    for sid, filename, line in (("S8", "rfq.md", 19), ("S9", "rfq.md", 20), ("S2", "request-mail.md", 13)):
        source = by_id[sid]
        if source["filename"] != filename or not source["chunk_id"].endswith(f"#L{line}"):
            raise ValueError(f"{sid} no longer refers to {filename} line {line}")
    print("후보\t후보 검증 통과\t검토 대기")
    for label, sid, text in CASES:
        probe(label, sid, text, by_id[sid]["text"], sources)
    changed_quote = by_id["S8"]["text"].replace("도착 희망", "도착 흐름")
    probe("인용문 변조 대조", "S8", REFERENCE, changed_quote, sources)
