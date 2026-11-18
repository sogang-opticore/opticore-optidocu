"""업로드 문서 → 조각(1.1.3) — 기존 Markdown 처리를 그대로 쓰고, PDF · Excel 조각에는 원본 위치가 붙는가 · 문서 사이 관계."""

import pytest

from optidocu.ingestion import upload
from optidocu.ingestion.build import doc_lines
from optidocu.ingestion.header import parse_header
from optidocu.ingestion.splitter import split_body
from optidocu.ingestion.upload import UploadFile, load_upload, relations

FIXTURES = __import__("pathlib").Path(__file__).resolve().parents[1] / "fixtures/synthetic/ingestion"
RFQ_ID, QUOTE_ID, NOTE_ID = ("11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222",
                             "33333333-3333-4333-8333-333333333333")


def test_markdown_upload_reuses_header_and_splitter():
    content = (FIXTURES / "line-header.md").read_bytes()
    loaded = load_upload(UploadFile(RFQ_ID, "rfq.md", "markdown", content))
    lines = doc_lines(content.decode("utf-8"))
    header = parse_header(lines)
    pieces, _ = split_body(lines, header.end_line, "intake/rfq.md")
    assert loaded.status == "processed" and loaded.rendered is None
    assert (loaded.title, loaded.header) == (header.title, header.fields)
    assert [(c.chunk.kind, c.chunk.locator.start, c.chunk.locator.end, c.chunk.text) for c in loaded.located] == \
           [(p.kind, p.start, p.end, p.text) for p in pieces]
    first = loaded.located[0]
    assert first.chunk.chunk_id == f"INTAKE/{RFQ_ID}/1#{first.chunk.locator}"
    assert [(o.kind, o.lines) for o in first.origins] == [("lines", str(first.chunk.locator))]


def test_pdf_and_xlsx_chunks_carry_page_and_cell_origins(make_pdf, make_xlsx):
    pdf = load_upload(UploadFile(RFQ_ID, "rfq.pdf", "pdf", make_pdf(
        ("p", "견적을 요청합니다."), ("table", [["요구번호", "요구"], ["R01", "형상 유지"]]), ("page",), ("p", "둘째 쪽"))))
    assert pdf.status == "processed" and pdf.units == ["p1", "p2"]
    rendered = doc_lines(pdf.rendered)
    by_text = {c.chunk.text: c for c in pdf.located}
    row = by_text["요구번호: R01 · 요구: 형상 유지"]
    assert row.chunk.kind == "table_row" and rendered[row.chunk.locator.start - 1] == "| R01 | 형상 유지 |"
    assert [(o.kind, o.page) for o in row.origins] == [("page", 1)]
    assert [o.page for o in by_text["둘째 쪽"].origins] == [2]

    def edit(book):
        book.active.title = "견적"
        book.active.append(["품번", "단가"])
        book.active.append(["B-MP120", 310])

    xlsx = load_upload(UploadFile(QUOTE_ID, "quote.xlsx", "xlsx", make_xlsx(edit)))
    [only] = xlsx.located
    assert only.chunk.text == "품번: B-MP120 · 단가: 310"
    assert [(o.kind, o.sheet, o.cells) for o in only.origins] == [("cells", "견적", "A2:B2")]


def test_multi_line_pdf_paragraph_merges_its_boxes_per_page(make_pdf):
    long = " ".join(["긴 문단은 여러 줄로 감긴다."] * 12)
    loaded = load_upload(UploadFile(RFQ_ID, "rfq.pdf", "pdf", make_pdf(("p", long))))
    [paragraph] = loaded.located
    assert paragraph.chunk.locator.end > paragraph.chunk.locator.start
    [origin] = paragraph.origins
    assert origin.page == 1 and origin.bbox[3] - origin.bbox[1] > 20     # one box spanning the wrapped lines


def test_svg_is_skipped_and_damaged_or_unloadable_files_fail_alone(monkeypatch):
    svg = load_upload(UploadFile(RFQ_ID, "drawing.svg", "svg", b"<svg/>"))
    assert (svg.status, svg.reason, svg.located) == ("skipped", "svg_drawing", [])
    broken = load_upload(UploadFile(RFQ_ID, "rfq.pdf", "pdf", b"%PDF-1.7 but not really a pdf"))
    assert (broken.status, broken.reason) == ("failed", "unreadable")

    def missing(_content):
        raise ImportError("pdfplumber")

    monkeypatch.setattr(upload, "render_pdf", missing)
    assert load_upload(UploadFile(RFQ_ID, "rfq.pdf", "pdf", b"%PDF-")).reason == "loader_unavailable"


def note(text: str, name: str = "rfq.md", document_id: str = RFQ_ID) -> upload.LoadedUpload:
    return load_upload(UploadFile(document_id, name, "markdown", text.encode()))


def test_relations_link_mention_and_missing_attachments():
    rfq = note("# RFQ\n\n견적표 [Quote](quote.xlsx)를 채워 주십시오.\n\n"
               "참고: Notes 2026.md와 drawing-B110.pdf, 도면 dwg-c.DWG 를 확인하십시오. spec 2.md 도 있습니다.\n\n"
               "이 문서 rfq.md 자체는 관계가 아니다.\n")
    quote = note("# 견적\n\n본문\n", "quote.xlsx", QUOTE_ID)
    notes = note("# 메모\n\nquote.xlsx 의 단가를 확인.\n", "Notes 2026.md", NOTE_ID)
    found = {(r.kind, r.from_document_id, r.to_document_id, r.matched) for r in relations([rfq, quote, notes])}
    assert found == {
        ("link", RFQ_ID, QUOTE_ID, "intake/quote.xlsx"),
        ("filename_mention", RFQ_ID, NOTE_ID, "notes 2026.md"),          # a name with a space, matched whole
        ("mentioned_not_uploaded", RFQ_ID, None, "drawing-B110.pdf"),
        ("mentioned_not_uploaded", RFQ_ID, None, "dwg-c.DWG"),
        ("filename_mention", NOTE_ID, QUOTE_ID, "quote.xlsx"),
    }
    # "2026.md" (tail of the uploaded name) and "2.md" (cut from "spec 2.md") are not reported as missing,
    # and a document naming itself is not a relation.
    assert not any(r.matched in ("2026.md", "2.md", "rfq.md") for r in relations([rfq, quote, notes]))


@pytest.mark.parametrize("text, name", [("drawing.pdf와 함께", "drawing.pdf"), ("첨부:drawing.pdf", "drawing.pdf"),
                                        ("(drawing.pdf)", "drawing.pdf"), ("도면(최종).pdf 참고", "도면(최종).pdf")])
def test_file_names_next_to_korean_particles_and_punctuation(text, name):
    [relation] = relations([note(f"# RFQ\n\n{text}\n")])
    assert (relation.kind, relation.matched) == ("mentioned_not_uploaded", name)


def test_legacy_ambiguous_attachment_is_neither_resolved_nor_missing():
    rfq = note("# RFQ\n\n견적 [quote](quote.md)와 QUOTE.md 참고.")
    first = note("# A", "quote.md", QUOTE_ID)
    second = note("# B", "QUOTE.md", NOTE_ID)
    assert relations([rfq, first, second]) == []
