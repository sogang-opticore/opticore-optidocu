"""Dated arrival and supplier-response claims must be grounded in the cited terms."""
import pytest

from optidocu.a_pipeline.a2 import extract


TABLE = "샘플11/14·양산첫회12/12 B-RECV 도착 희망"
MAIL = "10/16 17:00까지 견적표를 부탁드립니다. 샘플 60개는 11/14, 첫 양산 2,500개는 12/12 B-RECV 도착 희망입니다."
REPLY = "요구: 11/21 C-RECV 도착 희망 · 근거·제출: 확약일은 A 회신 요청"


def extract_one(text, quotes):
    refs = [{"source_id": f"S{i}", "quote": quote} for i, quote in enumerate(quotes, 1)]
    item = {"kind": "requirement", "text": text, "citation": refs[0], "supporting_citations": refs[1:]}
    class Single:
        def complete(self, stage, instruction, payload, schema):
            assert stage == "A2.extract"
            return schema.model_validate({"items": [item]})
    pending = []
    rows = extract(Single(), [{"text": quote, "chunk_id": str(i)} for i, quote in enumerate(quotes)], pending=pending)
    return rows, pending


@pytest.mark.parametrize("claim, quotes", [
    ("샘플 11월 14일, 첫 양산 12월 12일에 B-RECV 도착을 희망한다.", [TABLE]),
    ("첫 양산 2,500개는 12/12 B-RECV 도착을 희망한다.", [MAIL, TABLE]),
    ("11/21 C-RECV 도착을 희망하며 A가 고객에게 확약일을 회신하도록 요청한다.", [REPLY]),
    ("A가 확약일을 회신해 주세요.", ["확약일은 A 회신 요청"]),
    ("A에게 확약일 회신을 요청한다.", ["확약일은 A 회신 요청"]),
    ("2025년 11월 7일 정오 B-RECV 도착 희망.", ["도착 희망일·시각 KST: 2025-11-07 12:00 · 장소: B-RECV"]),
    ("11/7 오후 12시 B-RECV 도착 희망.", ["도착 희망일·시각 KST: 2025-11-07 12:00 · 장소: B-RECV"]),
    ("11/7 B-RECV 도착 희망.", ["도착 희망일·시각 KST: 2025-11-07 12:00 · 장소: B-RECV"]),
    ("샘플은 11/14 B-RECV 도착을 희망한다.", ["샘플 11/14 도착 희망.", "샘플 도착지: B-RECV."]),
    ("11/14 B-RECV 도착을 확약한다.", ["11/14 B-RECV 도착을 확약합니다."]),
    ("11/14 B-RECV 도착을 희망하며 아직 납기 확약이 아닙니다.", ["11/14 B-RECV 도착 희망. 납기 확약 아님."]),
    ("2025-10-14 17:00 KST까지 희망 납품일의 가능 여부와 필요한 선행조건을 회신한다.",
     ["회신기한은 2025-10-14 17:00 KST입니다. 희망 납품일의 가능 여부와 필요한 선행조건을 회신해 주세요."]),
])
def test_supported_delivery_claims(claim, quotes):
    rows, pending = extract_one(claim, quotes)
    assert [r["text"] for r in rows] == [claim]
    assert not pending


@pytest.mark.parametrize("claim, quotes", [
    ("샘플 12/12, 첫 양산 11/14 B-RECV 도착 희망.", [TABLE]),
    ("샘플 11/14, 첫 양산 12/12 C-RECV 도착 희망.", [TABLE]),
    ("샘플 11/14, 첫 양산 12/12 B-RECV 도착 희망.", ["100개/상자 기준 라벨, 샘플은 부분상자"]),
    ("샘플 10/16 17:00, 첫 양산 12/12 B-RECV 도착 희망.", [MAIL]),
    ("샘플 11/14, 첫 양산 12/12 B-RECV 도착을 확약합니다.", [TABLE]),
    ("샘플 11/14 B-RECV 도착을 희망하며 그대로 납품하겠습니다.", [TABLE]),
    ("샘플을 11/14 B-RECV 도착하도록 납품해 주세요.", [TABLE]),
    ("샘플을 11/14 B-RECV로 발송하기를 희망합니다.", [TABLE]),
    ("샘플 11/14 B-RECV 도착 희망.", ["샘플 11/14 도착 희망.", "첫 양산 도착지: B-RECV."]),
    ("11/7 18:00 B-RECV 도착 희망.", ["도착 희망일·시각 KST: 2025-11-07 12:00 · 장소: B-RECV"]),
    ("11/7 00:00 B-RECV 도착 희망.", ["도착 희망일·시각 KST: 2025-11-07 12:00 · 장소: B-RECV"]),
    ("샘플은 3/18 A-RECV 도착을 희망합니다.", ["샘플은 3/18 A-RECV 도착을 희망하지 않는다."]),
    ("3/18은 도착 희망일이다.", ["3/18은 도착 희망일이 아니다."]),
    ("3/18 도착을 확약합니다.", ["3/18 도착 확약은 아닙니다."]),
    ("2026-11-07 B-RECV 도착 희망.", ["도착 희망일·시각 KST: 2025-11-07 12:00 · 장소: B-RECV"]),
    ("11/21 C-RECV 도착을 희망하며, 확약일을 A로 회신해 달라.", [REPLY]),
    ("11/21 C-RECV 도착을 희망하며, A에게 확약일을 회신해 주세요.", [REPLY]),
    ("11/21 C-RECV 도착을 희망하며, B가 A에게 확약일을 회신한다.", [REPLY]),
    ("11/21 C-RECV 도착을 희망하며, A가 납품 가능일 또는 확약일을 회신한다.", [REPLY]),
])
def test_unsupported_delivery_claims_remain_pending(claim, quotes):
    rows, pending = extract_one(claim, quotes)
    assert not rows
    assert len(pending) == 1
    assert pending[0]["text"] == claim
    assert pending[0]["proposed_citation"]["quote"] == quotes[0]
