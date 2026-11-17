"""공통 구조(contracts/documents.py)의 형식 검사 — 올바른 값은 지나가고 틀린 값은 막히는가."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from optidocu.contracts.documents import (
    CONTRACT_VERSION,
    Chunk,
    ChunkSet,
    Diagnostic,
    DocRef,
    DocumentMeta,
    LineSpan,
    LoadFailure,
    SkippedDocument,
)

ROOT = Path(__file__).resolve().parents[2]
RFQ = DocRef(world_id="SCN-D01", doc_id="REQ-B-2025-9001-RFQ-v1", doc_revision="1.0")
DWG = DocRef(world_id="SCN-D01", doc_id="DWG-B-MP120", doc_revision="A")
HEADER = ["수량조건", "구분", "요청값", "확약 여부"]


def qty_row(line=21, **over):
    fields = dict(kind="table_row", section=["수량 조건"], table_header=HEADER,
                  text="수량조건: QTY-01 · 구분: 견적 생산로트 · 요청값: 2,000개 × 1로트 · 확약 여부: 요청 가정, 발주 아님")
    fields.update(over)
    return Chunk.make(RFQ, LineSpan(start=line, end=line), **fields)


def rfq_meta(**over):
    fields = dict(doc=RFQ, path="datasets/automotive-rfq/rfqs/D01/rfq.md", sha256="0" * 64, media="markdown",
                  title="고객 B 견적요청서", header_form="line", header_end_line=11,
                  available_at="2025-10-01T08:50:00+09:00")
    fields.update(over)
    return DocumentMeta(**fields)


def chunk_set(**over):
    fields = dict(dataset_version="AUTO-RFQ-2026-11-05-r1", packet_id="D01-intake", packet_sha256="1" * 64,
                  world_id="SCN-D01", request_id="REQ-B-2025-9001", request_rev="01", stage="intake",
                  as_of="2025-10-01T09:00:00+09:00", documents=[rfq_meta()], chunks=[qty_row(21), qty_row(22)])
    fields.update(over)
    return ChunkSet(**fields)


def test_table_row_chunk_passes():
    c = qty_row()
    assert c.chunk_id == "SCN-D01/REQ-B-2025-9001-RFQ-v1/1.0#L21"
    assert str(c.locator) == "L21"


@pytest.mark.parametrize("text,start,end", [("L13", 13, 13), ("L13-L14", 13, 14)])
def test_locator_round_trip(text, start, end):
    span = LineSpan.parse(text)
    assert (span.start, span.end) == (start, end)
    assert str(span) == text


@pytest.mark.parametrize("text", ["21", "L0", "L14-L13", "l13", "L13-14"])
def test_bad_locator_rejected(text):
    with pytest.raises((ValueError, ValidationError)):
        LineSpan.parse(text)


def test_chunk_id_must_match_doc_and_locator():
    good = qty_row()
    with pytest.raises(ValidationError):
        Chunk(**{**good.model_dump(), "chunk_id": "SCN-D01/REQ-B-2025-9001-RFQ-v1/1.0#L22"})


def test_table_row_needs_header_text_and_one_line():
    with pytest.raises(ValidationError):
        qty_row(table_header=None)
    with pytest.raises(ValidationError):
        qty_row(text="")
    with pytest.raises(ValidationError):
        Chunk.make(RFQ, LineSpan(start=21, end=22), kind="table_row", table_header=HEADER, text="x")


def test_list_item_and_paragraph_have_no_table_header():
    item = Chunk.make(RFQ, LineSpan(start=8, end=9), kind="list_item", text="통화는 KRW 다.")
    assert item.table_header is None
    with pytest.raises(ValidationError):
        Chunk.make(RFQ, LineSpan(start=13, end=13), kind="paragraph", table_header=HEADER, text="x")


@pytest.mark.parametrize("stamp", ["2025-10-01T09:00:00", "2025-10-01T00:00:00+00:00", "2025-10-01T09:00:00Z"])
def test_only_kst_times_pass(stamp):
    with pytest.raises(ValidationError):
        qty_row(effective_from=stamp)


def test_effective_until_not_before_from():
    with pytest.raises(ValidationError):
        qty_row(effective_from="2025-04-01T00:00:00+09:00", effective_until="2025-01-01T00:00:00+09:00")
    with pytest.raises(ValidationError):
        rfq_meta(effective_from="2025-04-01T00:00:00+09:00", effective_until="2025-01-01T00:00:00+09:00")


def test_chunk_set_links_and_json_round_trip():
    s = chunk_set()
    assert s.contract_version == CONTRACT_VERSION == "0.2" and s.contract_type == "chunk_set"
    assert ChunkSet.model_validate_json(s.model_dump_json()) == s
    with pytest.raises(ValidationError):
        chunk_set(chunks=[qty_row(21), qty_row(21)])
    with pytest.raises(ValidationError):
        chunk_set(documents=[])
    with pytest.raises(ValidationError):
        chunk_set(documents=[rfq_meta(), rfq_meta()])


def test_skipped_and_failed_documents_link_to_documents():
    svg = rfq_meta(doc=DWG, path="datasets/automotive-rfq/rfqs/D01/B120-A.svg", media="svg", header_form="none",
                   header_end_line=0, title="")
    skip = SkippedDocument(path=svg.path, doc=DWG, reason="svg_drawing")
    assert chunk_set(documents=[rfq_meta(), svg], skipped=[skip]).skipped == [skip]
    with pytest.raises(ValidationError):
        chunk_set(skipped=[skip])
    fail = LoadFailure(path="datasets/automotive-rfq/rfqs/D01/rfq.md", doc=RFQ, reason="sha_mismatch")
    with pytest.raises(ValidationError):
        chunk_set(failures=[fail])
    assert chunk_set(documents=[svg], chunks=[], failures=[fail]).failures == [fail]


def test_every_document_key_in_d01_intake_packet_fits_docref():
    packet = json.loads((ROOT / "datasets/automotive-rfq/manifests/packets/D01/intake.json").read_text(encoding="utf-8"))
    refs = [DocRef(world_id=d["world_id"], doc_id=d["doc_id"], doc_revision=d["doc_revision"]) for d in packet["documents"]]
    assert len(refs) == 465
    assert all(DocRef.parse(r.key) == r for r in refs)


def test_diagnostic_must_point_at_a_document_and_is_omitted_when_empty():
    """팀원 리뷰(2026-11-16)로 더한 진단 — 문서 정보에 있는 문서만 · 비면 JSON 에 쓰지 않는다."""
    note = Diagnostic(path="datasets/automotive-rfq/rfqs/D01/rfq.md", doc=RFQ, code="header_table_in_body",
                      locator=LineSpan(start=13, end=23), detail="x")
    s = chunk_set(diagnostics=[note])
    assert ChunkSet.model_validate_json(s.model_dump_json()) == s
    assert "diagnostics" in s.model_dump() and "diagnostics" not in chunk_set().model_dump()
    with pytest.raises(ValidationError, match="진단"):
        chunk_set(diagnostics=[note.model_copy(update={"doc": DWG})])
    with pytest.raises(ValidationError):
        Diagnostic(path=note.path, doc=RFQ, code="unknown_code")


def test_effective_status_is_omitted_when_empty_and_checked():
    """팀원 리뷰 1.1.1 ① — 문서 정보 · 조각의 효력 기간 뜻. 비면(날짜로 정한다) JSON 에 쓰지 않는다."""
    assert "effective_status" not in rfq_meta().model_dump() and "effective_status" not in qty_row().model_dump()
    unknown = rfq_meta(effective_status="unknown")
    assert unknown.model_dump()["effective_status"] == "unknown"
    assert DocumentMeta.model_validate_json(unknown.model_dump_json()) == unknown
    with pytest.raises(ValidationError, match="날짜가 있으면"):
        rfq_meta(effective_status="unknown", effective_from="2025-01-01T00:00:00+09:00")
    with pytest.raises(ValidationError, match="날짜가 없다"):
        qty_row(effective_status="stated")
