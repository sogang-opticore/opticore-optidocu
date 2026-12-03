"""New RFQ intake over HTTP: checked upload → durable record → scoped original download."""
import io
import zipfile
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from optidocu.backend.app import create_app
from optidocu.backend.config import Settings
from optidocu.backend.db import RfqIntake, Run

PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\n"
MD = "# 견적요청서\n\n요청번호: REQ-B-2026-0001\n\n| 요구번호 | 요구 |\n| --- | --- |\n| R01 | 형상 유지 |\n".encode()
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>'


def workbook():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
    return buffer.getvalue()


def settings_for(tmp_path, **limits):
    storage = (tmp_path / "storage").resolve()
    return Settings(tmp_path.resolve(), storage, f"sqlite:///{storage / 'state.sqlite3'}", **limits)


@pytest.fixture
def configured(tmp_path):
    return settings_for(tmp_path)


@pytest.fixture
def client(configured):
    with TestClient(create_app(configured)) as c:
        yield c


def files(rfq, *attachments):
    return [("rfq", rfq), *(("attachments", item) for item in attachments)]


def intake(client, **data):
    response = client.post("/api/v1/rfqs", data=data, files=files(
        ("rfq.pdf", PDF, "application/pdf"), ("spec.md", MD, "text/markdown"),
        ("../../drawing.svg", SVG, "image/svg+xml"), ("quote.xlsx", workbook(), "application/octet-stream")))
    assert response.status_code == 201, response.text
    return response.json()


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    return response.json()["error"]["message"]


def test_intake_keeps_order_detected_types_and_survives_restart(configured, client):
    body = intake(client, customer=" 고객 B ", customer_request_id="REQ-B-2026-0001", customer_request_rev="01",
                  received_at="2026-11-18T09:30:00+09:00", note="시험 접수")
    assert body["status"] == "received"
    assert (body["customer"], body["customer_request_id"], body["customer_request_rev"]) == ("고객 B", "REQ-B-2026-0001", "01")
    assert body["received_at"] == "2026-11-18T00:30:00+00:00"
    assert "분석 실행" in body["notice"]
    documents = body["documents"]
    assert [(d["ordinal"], d["role"], d["file_format"]) for d in documents] == [
        (1, "rfq", "pdf"), (2, "attachment", "markdown"), (3, "attachment", "svg"), (4, "attachment", "xlsx")]
    # Stored names drop client paths; media types come from the checked content, not the client header.
    assert documents[2]["filename"] == "drawing.svg"
    assert documents[3]["media_type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert client.get(f"/api/v1/rfqs/{body['id']}").json() == body
    with TestClient(create_app(configured)) as reopened:
        assert reopened.get(f"/api/v1/rfqs/{body['id']}").json() == body
        assert [item["id"] for item in reopened.get("/api/v1/rfqs").json()["intakes"]] == [body["id"]]


def test_reply_deadline_is_kept_changed_and_cleared(configured, client):
    body = intake(client, reply_due_at="2026-12-10T17:00:00+09:00")
    assert body["reply_due_at"] == "2026-12-10T08:00:00+00:00"
    url = f"/api/v1/rfqs/{body['id']}"
    changed = client.patch(url, json={"reply_due_at": "2026-12-12T12:00:00+09:00"})
    assert changed.status_code == 200 and changed.json() == {**body, "reply_due_at": "2026-12-12T03:00:00+00:00"}
    # A deadline may already be past (an overdue RFQ); only a timezone is required.
    assert client.patch(url, json={"reply_due_at": "2020-01-01T00:00:00+00:00"}).status_code == 200
    assert_error(client.patch(url, json={"reply_due_at": "2026-12-12T12:00:00"}), 422, "reply_due_at_timezone_required")
    assert_error(client.patch(url, json={}), 422, "invalid_request")
    assert_error(client.patch(url, json={"reply_due_at": None, "customer": "x"}), 422, "invalid_request")
    assert_error(client.patch(f"/api/v1/rfqs/{uuid4()}", json={"reply_due_at": None}), 404, "intake_not_found")
    assert_error(client.post("/api/v1/rfqs", data={"reply_due_at": "2026-12-10T17:00:00"},
                             files=files(("rfq.md", MD, "text/markdown"))), 422, "reply_due_at_timezone_required")
    assert client.patch(url, json={"reply_due_at": None}).json()["reply_due_at"] is None
    with TestClient(create_app(configured)) as reopened:
        assert reopened.get(url).json() == {**body, "reply_due_at": None}


def test_missing_optional_fields_default_and_list_is_newest_first(client):
    first = client.post("/api/v1/rfqs", files=files(("rfq.md", MD, "text/markdown"))).json()
    assert first["received_at"] == first["created_at"]
    assert first["reply_due_at"] is None
    assert (first["customer"], first["note"], [d["role"] for d in first["documents"]]) == (None, "", ["rfq"])
    second = intake(client)
    listed = client.get("/api/v1/rfqs").json()["intakes"]
    assert [item["id"] for item in listed] == [second["id"], first["id"]]
    assert [item["id"] for item in client.get("/api/v1/rfqs?limit=1").json()["intakes"]] == [second["id"]]
    assert_error(client.get("/api/v1/rfqs?limit=0"), 422, "invalid_request")


def test_original_download_is_scoped_to_its_intake(client):
    first, second = intake(client), intake(client, note="두 번째")
    rfq = first["documents"][0]
    response = client.get(f"/api/v1/rfqs/{first['id']}/documents/{rfq['id']}")
    assert response.status_code == 200 and response.content == PDF
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"].startswith("attachment;")
    other = second["documents"][0]["id"]
    assert_error(client.get(f"/api/v1/rfqs/{first['id']}/documents/{other}"), 404, "document_not_in_intake")
    assert_error(client.get(f"/api/v1/rfqs/{uuid4()}/documents/{rfq['id']}"), 404, "intake_not_found")
    assert_error(client.get(f"/api/v1/rfqs/{uuid4()}"), 404, "intake_not_found")
    assert_error(client.get("/api/v1/rfqs/not-a-uuid"), 422, "invalid_request")


@pytest.mark.parametrize("rfq, code", [
    (("rfq.hwt", b"HWP Document File", "application/x-hwp"), "unsupported_format"),
    (("rfq.hwp", b"HWP Document File", "application/x-hwp"), "format_mismatch"),
    (("rfq", PDF, "application/pdf"), "unsupported_format"),
    (("rfq.pdf", MD, "application/pdf"), "format_mismatch"),
    (("rfq.xlsx", b"PK\x03\x04 broken", "application/octet-stream"), "format_mismatch"),
    (("rfq.md", b"\xff\xfe\x00\x00", "text/markdown"), "format_mismatch"),
])
def test_unsupported_or_mismatched_rfq_is_rejected_without_a_record(client, rfq, code):
    assert_error(client.post("/api/v1/rfqs", files=files(rfq)), 415, code)
    assert client.get("/api/v1/rfqs").json()["intakes"] == []


def test_a_bad_attachment_rejects_the_whole_intake(client):
    message = assert_error(client.post("/api/v1/rfqs", files=files(
        ("rfq.pdf", PDF, "application/pdf"), ("spec.md", MD, "text/markdown"),
        ("drawing.svg", b"<html></html>", "image/svg+xml"))), 415, "format_mismatch")
    assert message.startswith("첨부 2:")
    assert client.get("/api/v1/rfqs").json()["intakes"] == []


def test_empty_duplicate_and_missing_files_are_rejected(client):
    message = assert_error(client.post("/api/v1/rfqs", files=files(
        ("rfq.pdf", PDF, "application/pdf"), ("empty.md", b"", "text/markdown"))), 400, "empty_document")
    assert "첨부 1" in message
    assert_error(client.post("/api/v1/rfqs", files=files(
        ("rfq.md", MD, "text/markdown"), ("copy.md", MD, "text/markdown"))), 400, "duplicate_document")
    assert_error(client.post("/api/v1/rfqs", data={"customer": "고객 B"}), 422, "invalid_request")
    assert client.get("/api/v1/rfqs").json()["intakes"] == []


def test_size_and_count_limits(tmp_path):
    settings = settings_for(tmp_path, max_upload_bytes=len(PDF), max_intake_files=2, max_intake_bytes=2 * len(PDF))
    with TestClient(create_app(settings)) as client:
        assert_error(client.post("/api/v1/rfqs", files=files(("rfq.pdf", PDF + b"x", "application/pdf"))),
                     413, "upload_too_large")
        small = [("a.md", b"# a", "text/markdown"), ("b.md", b"# b", "text/markdown")]
        assert_error(client.post("/api/v1/rfqs", files=files(("rfq.pdf", PDF, "application/pdf"), *small)),
                     400, "too_many_files")
        assert_error(client.post("/api/v1/rfqs", files=files(
            ("rfq.pdf", PDF, "application/pdf"), ("big.md", b"#" * len(PDF) + b"!", "text/markdown"))),
            413, "intake_too_large")
        assert client.get("/api/v1/rfqs").json()["intakes"] == []


@pytest.mark.parametrize("received_at, status, code", [
    ("2026-11-18T09:30:00", 422, "received_at_timezone_required"),
    ((datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(), 422, "received_at_in_future"),
    ("not a time", 422, "invalid_request"),
])
def test_received_at_must_be_a_past_time_with_timezone(client, received_at, status, code):
    response = client.post("/api/v1/rfqs", data={"received_at": received_at},
                           files=files(("rfq.md", MD, "text/markdown")))
    assert_error(response, status, code)


def test_overlong_form_fields_are_rejected(client):
    response = client.post("/api/v1/rfqs", data={"customer": "가" * 129}, files=files(("rfq.md", MD, "text/markdown")))
    assert_error(response, 422, "invalid_request")


def test_intake_records_no_run(client):
    intake(client)
    with client.app.state.backend.sessions() as session:
        assert session.scalar(select(func.count()).select_from(Run)) == 0
        assert session.scalar(select(func.count()).select_from(RfqIntake)) == 1


def test_optional_token_guards_intake(tmp_path):
    base = settings_for(tmp_path)
    settings = Settings(base.repository_root, base.storage_root, base.database_url, api_token="test-only-token")
    with TestClient(create_app(settings)) as client:
        assert_error(client.post("/api/v1/rfqs", files=files(("rfq.md", MD, "text/markdown"))), 401, "unauthorized")
        assert_error(client.get("/api/v1/rfqs"), 401, "unauthorized")
        headers = {"Authorization": "Bearer test-only-token"}
        created = client.post("/api/v1/rfqs", files=files(("rfq.md", MD, "text/markdown")), headers=headers)
        assert created.status_code == 201
        assert client.get(f"/api/v1/rfqs/{created.json()['id']}", headers=headers).status_code == 200


@pytest.mark.parametrize("first, second", [
    ("quote.md", "archive/QUOTE.md"),
    ("견적.md", "견적.MD"),
])
def test_duplicate_display_names_reject_entire_intake(client, first, second):
    response = client.post("/api/v1/rfqs", files=files(
        ("rfq.pdf", PDF), (first, b"# Price A"), (second, b"# Price B")))
    assert "첨부 2" in assert_error(response, 400, "duplicate_filename")
    assert client.get("/api/v1/rfqs").json()["intakes"] == []
