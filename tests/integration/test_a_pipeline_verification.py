"""A 파이프라인 검증 — 이력 등록 범위 · 과거 사례 검색 · 메일 접수(2026-11-19, feature/a-pipeline 기준).

기존 시험이 다루지 않는 세 가지를 실제 공유 데이터로 확인한다. 평가 정답(evaluation/)은 쓰지 않는다.
- 이력 등록: 보고서의 172개 문서 · 1,782개 레코드, 회사 기록과 H 사례만, 판단 시점(2025-10-01) 이전 문서만.
- 검색: 신규 RFQ 원문이 스스로 밝힌 선행 요청(예: D01 → REQ-B-2025-0021 = H21)을, 요청번호를 지운 질의로도 찾는가.
  실제 설정과 같은 E5 모델이 필요해 `OPTIDOCU_E5_DIR` 이 없으면 건너뛴다.
- 메일 접수: 한글 첨부 이름 · HTML 본문 · 서명 이미지 · 전달 메일 · 메일 첨부와 같은 파일의 별도 업로드.
"""
import io
import json
import os
import re
from collections import Counter
from email.message import EmailMessage
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from optidocu.a_pipeline.history import HistoryIndex, _utc, load_dataset_history
from optidocu.a_pipeline.retrieval import identifiers
from optidocu.ingestion.links import strip_links
from optidocu.backend.app import create_app
from optidocu.backend.config import Settings

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "datasets/automotive-rfq"
FIRST_JUDGMENT = "2025-10-01T09:00:00+09:00"      # 신규 요청 24건의 접수 판단 시각(가장 이른 시점)
# 신규 RFQ 본문이 적은 선행 요청 → 같은 번호의 과거 사례(업무 원문에서 읽은 사실, 평가 정답 아님)
PREDECESSOR = {"D01": "H21", "D02": "H18", "D03": "H10", "D04": "H18", "D05": "H14"}


@pytest.fixture(scope="module")
def history():
    return load_dataset_history(ROOT)


def test_history_registers_only_company_and_past_case_records(history):
    sources = {r.source: r.kind for r in history}
    assert len(sources) == 172 and len(history) == 1782                  # 보고서 수치
    assert Counter(sources.values()) == {"company_document": 85, "historical_reply": 63, "assignment": 24}
    for source in sources:
        parts = source.split("/")
        assert parts[2] == "company-a" or (parts[2] == "histories" and re.fullmatch(r"H\d\d", parts[3])), source
    assert max(_utc(r.available_at) for r in history) <= _utc(FIRST_JUDGMENT)
    assert {r.case_id for r in history if r.kind != "company_document"} <= {f"H{i:02d}" for i in range(1, 25)}


@pytest.mark.parametrize("case", [f"D0{i}" for i in range(1, 9)])
def test_benchmark_history_stays_inside_the_intake_allowlist(case):
    packet = json.loads((DATA / f"manifests/packets/{case}/intake.json").read_text(encoding="utf-8"))
    allowed = {d["path"]: d["sha256"] for d in packet["documents"]}
    sources = {r.source for r in load_dataset_history(ROOT, case)}
    assert sources and sources <= allowed.keys()


def rfq_text(case: str) -> str:
    """신규 RFQ 의 고객 문서 글(링크 이름만) — 요청번호는 지워 번호 일치만으로 찾지 못하게 한다."""
    folder = DATA / "rfqs" / case
    text = strip_links("\n".join(p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.md")) if "mail" not in p.name.casefold()))[0]
    return re.sub(r"REQ-[BC]-2025-\d{4}\S*|QTE-\S+", "", text)


@pytest.mark.parametrize("mail_name", ["request-mail.md", "MAIL.md", "Request-Mail.md"])
def test_rfq_text_excludes_mail_regardless_of_case(tmp_path, monkeypatch, mail_name):
    monkeypatch.setitem(rfq_text.__globals__, "DATA", tmp_path)
    folder = tmp_path / "rfqs" / "sample"
    folder.mkdir(parents=True)
    (folder / mail_name).write_text("mail-only", encoding="utf-8")
    (folder / "rfq.md").write_text("request-only", encoding="utf-8")
    assert rfq_text("sample").strip() == "request-only"


def request_query(case: str) -> str:
    """요청 품목 · 요구 표 전체를 한 질의로(긴 질의)."""
    return "\n".join(line for line in rfq_text(case).splitlines() if line.startswith("|") and not set(line) <= set("|- "))


@pytest.fixture(scope="module")
def index(history, tmp_path_factory):
    if not os.environ.get("OPTIDOCU_E5_DIR"):
        pytest.skip("OPTIDOCU_E5_DIR 가 없어 실제 E5 검색을 시험하지 않는다")
    pytest.importorskip("onnxruntime")
    built = HistoryIndex(tmp_path_factory.mktemp("history") / "a-history.sqlite3")
    built.register("A", "금속부품", history)
    return built


def ranks(index, query_of, codes_of=lambda case: ()) -> dict:
    out = {}
    for case, expected in PREDECESSOR.items():
        hits = index.search("A", "금속부품", query_of(case), purpose="routing", as_of=FIRST_JUDGMENT, limit=5,
                            codes=codes_of(case))
        found = [h["case_id"] for h in hits]
        out[case] = (expected, found.index(expected) + 1 if expected in found else None, found)
    return out


def part_number(case: str) -> str:
    return re.search(r"\b([BC]-[A-Z]{2}\d{3})\b", (DATA / "rfqs" / case / "rfq.md").read_text(encoding="utf-8")).group(1)


def test_part_number_query_finds_the_predecessor_in_the_top_five(index):
    # 2026-11-19 측정: D01 1위 · D02 4위 · D03 3위 · D04 4위 · D05 2위
    result = ranks(index, part_number)
    assert all(rank for _, rank, _ in result.values()), result


QUESTION = "반복품 재견적 단가와 납기 검토"      # 모델이 쓰는 질문처럼 품번이 빠진 짧은 질문


def rfq_codes(case: str) -> list[str]:
    return identifiers(rfq_text(case))


def test_question_without_part_number_finds_the_predecessor_with_rfq_codes(index):
    # 2026-11-19 측정: 식별자 없이 5건 중 2건(D01 1위 · D03 2위) → RFQ 식별자를 쓰면 5건 모두
    assert sum(1 for _, rank, _ in ranks(index, lambda case: QUESTION).values() if rank) == 2
    result = ranks(index, lambda case: QUESTION, rfq_codes)
    assert all(rank for _, rank, _ in result.values()), result


def test_long_request_query_improves_with_rfq_codes(index):
    baseline = ranks(index, request_query)
    result = ranks(index, request_query, rfq_codes)
    baseline_hits = sum(1 for _, rank, _ in baseline.values() if rank)
    with_codes = sum(1 for _, rank, _ in result.values() if rank)
    assert with_codes >= 3 and with_codes > baseline_hits, (baseline, result)


def test_long_request_query_with_codes_finds_every_predecessor(index):
    result = ranks(index, request_query, rfq_codes)
    assert all(rank for _, rank, _ in result.values()), result


def workbook() -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    book.active.title = "검토"
    book.active.append(["항목", "요청"])
    book.active.append(["수량", "2000"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def inquiry(*extra) -> bytes:
    mail = EmailMessage()
    mail["Subject"], mail["From"], mail["To"] = "[견적요청] B-TEST 브래킷", "buyer@example.com", "sales@example.com"
    mail.set_content("<p>첨부 <b>검토표.xlsx</b>를 확인하세요.</p><script>alert('x')</script>"
                     "<table><tr><td>수량</td><td>2000</td></tr></table>", subtype="html")
    mail.add_attachment(workbook(), maintype="application",
                        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="검토표.xlsx")
    for add in extra:
        add(mail)
    return mail.as_bytes()


@pytest.fixture
def client(tmp_path):
    root = tmp_path.resolve()
    with TestClient(create_app(Settings(root, root / "storage", f"sqlite:///{root / 'state.sqlite3'}"))) as c:
        yield c


def post_mail(client, data):
    return client.post("/api/v1/rfqs", files={"rfq": ("inquiry.eml", data, "message/rfc822")})


def test_mail_with_korean_attachment_and_html_body(client):
    created = post_mail(client, inquiry())
    assert created.status_code == 201, created.text
    assert [(d["filename"], d["file_format"]) for d in created.json()["documents"]] == [
        ("inquiry.eml", "email"), ("검토표.xlsx", "xlsx")]
    chunks = client.get(f"/api/v1/rfqs/{created.json()['id']}/chunks").json()
    mail_id = created.json()["documents"][0]["id"]
    texts = [c["chunk"]["text"] for c in chunks["chunks"] if c["document_id"] == mail_id]
    assert "첨부 검토표.xlsx를 확인하세요." in texts and not any("alert" in t for t in texts)
    assert [(r["kind"], r["matched"]) for r in chunks["relations"]] == [("filename_mention", "검토표.xlsx")]


def logo(mail):
    mail.add_attachment(b"\x89PNG\r\n\x1a\n" + b"0" * 20, maintype="image", subtype="png", filename="logo.png")


def forwarded(mail):
    original = EmailMessage()
    original["Subject"] = "원래 요청"
    original.set_content("이전 메일의 납기 조건: 11월 30일 도착")
    mail.add_attachment(original)


def test_mail_with_signature_image_is_received_and_the_image_is_reported(client):
    created = post_mail(client, inquiry(logo))
    assert created.status_code == 201, created.text
    assert [d["filename"] for d in created.json()["documents"]] == ["inquiry.eml", "검토표.xlsx"]
    chunks = client.get(f"/api/v1/rfqs/{created.json()['id']}/chunks").json()
    notes = [(d["code"], d["detail"]) for d in chunks["diagnostics"]]
    assert notes == [("attachment_not_registered", "logo.png: 지원하지 않는 형식 — 접수 문서로 분리하지 않았다")]


def test_forwarded_original_message_becomes_a_document(client):
    created = post_mail(client, inquiry(forwarded))
    assert created.status_code == 201, created.text
    documents = created.json()["documents"]
    assert [(d["filename"], d["file_format"]) for d in documents] == [
        ("inquiry.eml", "email"), ("검토표.xlsx", "xlsx"), ("forwarded-1.eml", "email")]
    chunks = client.get(f"/api/v1/rfqs/{created.json()['id']}/chunks").json()
    forwarded_id = documents[2]["id"]
    assert any("11월 30일" in c["chunk"]["text"] for c in chunks["chunks"] if c["document_id"] == forwarded_id)


def test_mail_attachment_also_uploaded_separately_is_kept_once(client):
    response = client.post("/api/v1/rfqs", files=[("rfq", ("inquiry.eml", inquiry(), "message/rfc822")),
                                                  ("attachments", ("검토표.xlsx", workbook(), "application/octet-stream"))])
    assert response.status_code == 201, response.text
    assert [d["filename"] for d in response.json()["documents"]] == ["inquiry.eml", "검토표.xlsx"]
    chunks = client.get(f"/api/v1/rfqs/{response.json()['id']}/chunks").json()
    assert not [d for d in chunks["diagnostics"] if d["code"] == "attachment_not_registered"]
