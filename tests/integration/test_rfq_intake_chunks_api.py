"""Intake files → chunks with source locations over HTTP, plus links between the uploaded files."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from optidocu.backend.app import create_app
from optidocu.backend.config import Settings
from optidocu.contracts.documents import Chunk
from optidocu.ingestion.build import doc_lines
from optidocu.ingestion.upload import LOADER_VERSION

NOTES = "# 검토 메모\n\n문서번호: NOTE-1 · 개정: 1.0\n\n견적표 [quote](quote.xlsx)의 단가를 확인한다.\n".encode()
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"/>'


def compact(origins):
    return [{key: value for key, value in origin.items() if value is not None} for origin in origins]


@pytest.fixture
def configured(tmp_path):
    storage = (tmp_path / "storage").resolve()
    return Settings(tmp_path.resolve(), storage, f"sqlite:///{storage / 'state.sqlite3'}")


@pytest.fixture
def client(configured):
    with TestClient(create_app(configured)) as c:
        yield c


@pytest.fixture
def intake(client, make_pdf, make_xlsx):
    def quote(book):
        book.active.title = "견적"
        book.active.append(["품번", "수량", "단가"])
        book.active.append(["B-MP120", 2000, 310])

    pdf = make_pdf(("p", "고객 B 견적요청서. 첨부 quote.xlsx와 drawing-B110.pdf를 확인하십시오."),
                   ("table", [["요구번호", "요구"], ["R01", "형상 유지"], ["R02", "50개/상자"]]),
                   ("page",), ("p", "납기는 11월 말입니다."))
    response = client.post("/api/v1/rfqs", files=[
        ("rfq", ("rfq.pdf", pdf, "application/pdf")),
        ("attachments", ("quote.xlsx", make_xlsx(quote), "application/octet-stream")),
        ("attachments", ("notes.md", NOTES, "text/markdown")),
        ("attachments", ("drawing.svg", SVG, "image/svg+xml"))])
    assert response.status_code == 201, response.text
    return response.json()


def test_chunks_have_source_locations_and_attachment_links(client, intake):
    response = client.get(f"/api/v1/rfqs/{intake['id']}/chunks")
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["intake_id"], body["loader_version"]) == (intake["id"], LOADER_VERSION)
    ids = {d["filename"]: d["id"] for d in intake["documents"]}
    documents = {d["filename"]: d for d in body["documents"]}
    assert {name: (d["status"], d["reason"]) for name, d in documents.items()} == {
        "rfq.pdf": ("processed", None), "quote.xlsx": ("processed", None),
        "notes.md": ("processed", None), "drawing.svg": ("skipped", "svg_drawing")}
    assert documents["rfq.pdf"]["units"] == ["p1", "p2"] and documents["quote.xlsx"]["units"] == ["견적"]
    assert documents["notes.md"]["header"] == {"문서번호": "NOTE-1", "개정": "1.0"}
    # quote.xlsx is mentioned by the RFQ and linked from the notes; nothing points at notes.md or the drawing.
    assert {name: d["referenced"] for name, d in documents.items()} == {
        "rfq.pdf": None, "quote.xlsx": True, "notes.md": False, "drawing.svg": False}
    relations = {(r["kind"], r["from_document_id"], r["to_document_id"], r["matched"]) for r in body["relations"]}
    assert relations == {
        ("filename_mention", ids["rfq.pdf"], ids["quote.xlsx"], "quote.xlsx"),
        ("mentioned_not_uploaded", ids["rfq.pdf"], None, "drawing-B110.pdf"),
        ("link", ids["notes.md"], ids["quote.xlsx"], "intake/quote.xlsx"),
    }
    chunks = {c["chunk"]["text"]: c for c in body["chunks"]}
    row = chunks["요구번호: R02 · 요구: 50개/상자"]
    assert row["document_id"] == ids["rfq.pdf"] and row["chunk"]["kind"] == "table_row"
    assert row["origins"][0]["kind"] == "page" and row["origins"][0]["page"] == 1 and len(row["origins"][0]["bbox"]) == 4
    assert chunks["납기는 11월 말입니다."]["origins"][0]["page"] == 2
    price = chunks["품번: B-MP120 · 수량: 2000 · 단가: 310"]
    assert compact(price["origins"]) == [{"kind": "cells", "sheet": "견적", "cells": "A2:C2"}]
    memo = chunks["견적표 quote의 단가를 확인한다."]
    assert compact(memo["origins"]) == [{"kind": "lines", "lines": memo["chunk"]["chunk_id"].split("#")[1]}]
    for item in body["chunks"]:     # every chunk is a valid shared-contract chunk
        Chunk.model_validate(item["chunk"])
        assert item["chunk"]["chunk_id"].startswith(f"INTAKE/{item['document_id']}/1#L")


def test_chunk_line_ranges_point_into_the_rendered_text(client, intake):
    body = client.get(f"/api/v1/rfqs/{intake['id']}/chunks").json()
    for document in intake["documents"]:
        if document["file_format"] == "svg":
            response = client.get(f"/api/v1/rfqs/{intake['id']}/documents/{document['id']}/rendered")
            assert response.status_code == 409 and response.json()["error"]["code"] == "rendered_not_available"
            continue
        response = client.get(f"/api/v1/rfqs/{intake['id']}/documents/{document['id']}/rendered")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")
        assert response.headers["x-content-type-options"] == "nosniff"
        lines = doc_lines(response.text)
        for item in (c for c in body["chunks"] if c["document_id"] == document["id"]):
            start, end = item["chunk"]["locator"]["start"], item["chunk"]["locator"]["end"]
            assert end <= len(lines)
            if item["chunk"]["kind"] == "table_row":
                values = [v.split(": ", 1)[-1] for v in item["chunk"]["text"].split(" · ")]
                assert all(v in lines[start - 1] for v in values)
    notes = next(d for d in intake["documents"] if d["filename"] == "notes.md")
    assert client.get(f"/api/v1/rfqs/{intake['id']}/documents/{notes['id']}/rendered").text == NOTES.decode()


def test_chunks_are_kept_and_read_back_unchanged(client, configured, intake):
    first = client.get(f"/api/v1/rfqs/{intake['id']}/chunks").json()
    stored = configured.storage_root / f"intakes/{intake['id']}/chunks-{LOADER_VERSION}.json"
    assert stored.is_file()
    assert client.get(f"/api/v1/rfqs/{intake['id']}/chunks").json() == first
    with TestClient(create_app(configured)) as reopened:
        assert reopened.get(f"/api/v1/rfqs/{intake['id']}/chunks").json() == first


def test_a_damaged_pdf_fails_alone(client):
    created = client.post("/api/v1/rfqs", files=[
        ("rfq", ("rfq.pdf", b"%PDF-1.7 truncated", "application/pdf")),
        ("attachments", ("notes.md", NOTES, "text/markdown"))]).json()
    body = client.get(f"/api/v1/rfqs/{created['id']}/chunks").json()
    assert [(d["filename"], d["status"], d["reason"]) for d in body["documents"]] == [
        ("rfq.pdf", "failed", "unreadable"), ("notes.md", "processed", None)]
    assert body["chunks"] and all(c["document_id"] != body["documents"][0]["document_id"] for c in body["chunks"])
    rfq = body["documents"][0]["document_id"]
    assert client.get(f"/api/v1/rfqs/{created['id']}/documents/{rfq}/rendered").status_code == 409


def test_unknown_intake_or_document(client, intake):
    assert client.get(f"/api/v1/rfqs/{uuid4()}/chunks").json()["error"]["code"] == "intake_not_found"
    response = client.get(f"/api/v1/rfqs/{intake['id']}/documents/{uuid4()}/rendered")
    assert response.status_code == 404 and response.json()["error"]["code"] == "document_not_in_intake"


def test_overwide_sheet_preserves_original_and_sibling_chunks(client, make_xlsx, monkeypatch):
    from optidocu.ingestion import convert
    monkeypatch.setattr(convert, "MAX_SHEET_COLUMNS", 2)

    def edit(book):
        book.active["A1"] = "단가"
        book.active.merge_cells("A1:C1")
    workbook = make_xlsx(edit)
    created = client.post("/api/v1/rfqs", files=[
        ("rfq", ("notes.md", NOTES)), ("attachments", ("quote.xlsx", workbook))]).json()
    url = f"/api/v1/rfqs/{created['id']}"
    body = client.get(f"{url}/chunks").json()
    notes, quote = body["documents"]
    assert notes["status"] == "processed" and notes["chunk_count"] > 0
    assert (quote["status"], quote["reason"]) == ("failed", "xlsx_limit_exceeded")
    assert "2열" in quote["detail"]
    assert client.get(f"{url}/documents/{quote['document_id']}").content == workbook


WORD_BODY = (
    '<w:p><w:pPr><w:pStyle w:val="1"/></w:pPr><w:r><w:t>요구 사항</w:t></w:r></w:p>'
    '<w:p><w:r><w:t>첨부 drawing-B110.pdf 기준으로 견적을 회신해 주십시오.</w:t></w:r></w:p>'
    '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>품번</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>수량</w:t></w:r></w:p></w:tc></w:tr>'
    '<w:tr><w:tc><w:p><w:r><w:t>B-MP120</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>2,000</w:t></w:r></w:p></w:tc></w:tr>'
    '</w:tbl>'
)
WORD_STYLES = '<w:style w:type="paragraph" w:styleId="1"><w:name w:val="heading 1"/></w:style>'


def test_word_upload_gives_paragraph_and_table_row_locations(client, make_docx):
    from email.message import EmailMessage

    word = make_docx(WORD_BODY, WORD_STYLES)
    response = client.post("/api/v1/rfqs", files=[("rfq", ("요청서.docx", word, "application/octet-stream"))])
    assert response.status_code == 201, response.text
    [document] = response.json()["documents"]
    assert (document["file_format"], document["media_type"]) == (
        "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    packet = client.get(f"/api/v1/rfqs/{response.json()['id']}/chunks").json()
    assert packet["documents"][0]["status"] == "processed"
    located = {c["chunk"]["text"]: compact(c["origins"]) for c in packet["chunks"]}
    assert located["첨부 drawing-B110.pdf 기준으로 견적을 회신해 주십시오."] == [{"kind": "paragraph", "paragraph": 2}]
    assert located["품번: B-MP120 · 수량: 2,000"] == [{"kind": "table", "table": 1, "row": 2}]
    assert [(r["kind"], r["matched"]) for r in packet["relations"]] == [("mentioned_not_uploaded", "drawing-B110.pdf")]
    rendered = client.get(f"/api/v1/rfqs/{response.json()['id']}/documents/{document['id']}/rendered")
    assert rendered.status_code == 200 and "| B-MP120 | 2,000 |" in rendered.text

    # A Word file attached to a mail becomes its own document of the intake.
    mail = EmailMessage()
    mail["Subject"], mail["From"] = "[견적요청] B-MP120", "buyer@example.com"
    mail.set_content("첨부한 요청서.docx를 확인해 주십시오.")
    mail.add_attachment(word, maintype="application", subtype="vnd.openxmlformats-officedocument.wordprocessingml.document",
                        filename="요청서.docx")
    created = client.post("/api/v1/rfqs", files={"rfq": ("inquiry.eml", mail.as_bytes(), "message/rfc822")})
    assert created.status_code == 201, created.text
    assert [(d["filename"], d["file_format"]) for d in created.json()["documents"]] == [
        ("inquiry.eml", "email"), ("요청서.docx", "docx")]
