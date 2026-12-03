"""과거 업무 이력 열람 HTTP — 목록 · 사례 한 건 · 문서 한 건, 권한과 보이는 범위. 모델 · 임베딩을 부르지 않는다."""
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from optidocu.a_pipeline.history import HistoryIndex
from optidocu.backend.app import create_app
from optidocu.backend.config import Settings

from tests.unit.test_b_pipeline import HashEmbedder, record   # noqa: E402  (같은 가짜 임베딩)

SCOPE = {"company": "가상전자", "division": "모듈"}


def row(doc_id, text, *, locator, title, target="", codes=(), issued="", piece="paragraph", **fields):
    return {**record(doc_id, text, locator=locator, title=title, **fields), "target": target, "codes": list(codes),
            "issued": issued, "piece": piece, **({"scope_kind": "specific"} if target else {})}


@pytest.fixture
def client(tmp_path, monkeypatch):
    config = tmp_path / "directory.json"
    config.write_text(json.dumps({
        "scopes": [{**SCOPE, "owner": "owner", "departments": {"품질팀": ["qa"]}},
                   {"company": "다른회사", "division": "모듈", "owner": "other", "departments": {}}],
        "actor_tokens": {hashlib.sha256(s.encode()).hexdigest(): s for s in ("owner", "qa", "other")}}))
    monkeypatch.setenv("OPTIDOCU_A_DIRECTORY", str(config))
    root = (tmp_path / "storage").resolve()
    with TestClient(create_app(Settings(tmp_path, root, f"sqlite:///{root / 'state.db'}", api_token="web"))) as c:
        index = HistoryIndex(root / "a-history.sqlite3", embedder=HashEmbedder())
        case = dict(case_id="H03", target="B-MP120 / DWG-B-MP120 A", codes=("req-b-2025-0003", "b-mp120"))
        index.register("가상전자", "모듈", [
            row("H03-INTAKE", "항목: 수신 · 내용: 2025-03-04 10:00", locator="L14", title="RFQ 접수·담당배정표 / 접수 정보",
                kind="assignment", issued="2025-03-04", piece="table_row", available="2025-03-04T10:20:00+09:00", **case),
            row("H03-INTAKE", "항목: 회신기한 · 내용: 3월 11일 17:00", locator="L15", title="RFQ 접수·담당배정표 / 접수 정보",
                kind="assignment", issued="2025-03-04", piece="table_row", available="2025-03-04T10:20:00+09:00", **case),
            row("H03-QA", "품질팀은 초도품 성적서를 출하 전에 제출했다.", locator="L9", title="품질 검토회신 / 검사",
                kind="historical_reply", department="품질팀", issued="2025-03-06", available="2025-03-06T15:00:00+09:00",
                **case),
            row("QS-12", "초도품 치수검사 시편은 로트당 5개로 한다.", locator="L3", title="초도품 검사 기준 / 시편",
                revision="C", start="2026-03-01T00:00:00+09:00", issued="2026-03-01"),
            row("QS-12", "지난 판의 시편 수량이다.", locator="L3", title="초도품 검사 기준 / 시편", revision="B",
                start="2025-01-01T00:00:00+09:00", end="2026-03-01T00:00:00+09:00"),
        ])
        index.register("다른회사", "모듈", [row("X-1", "다른 회사의 기록", locator="L1", title="다른 회사 문서")])
        yield c


def get(client, path, actor="owner", **params):
    return client.get("/api/v1/history" + path, params={**SCOPE, **params},
                      headers={"Authorization": "Bearer web", "X-A-Actor-Key": actor})


def test_records_list_cases_with_metadata_and_effective_company_documents(client):
    response = get(client, "/records")
    assert response.status_code == 200, response.text
    body = response.json()
    case, = body["cases"]
    assert (case["case_id"], case["request"], case["customer"]) == ("H03", "REQ-B-2025-0003", "B")
    assert case["parts"] == [{"part": "B-MP120", "revision": "A"}]
    assert (case["received_on"], case["period_from"], case["period_to"]) == ("2025-03-04", "2025-03-04", "2025-03-06")
    assert [(d["doc_id"], d["kind_label"], d["title"], d["department"], d["pieces"]) for d in case["documents"]] == [
        ("H03-INTAKE", "과거 배정", "RFQ 접수·담당배정표", "", 2), ("H03-QA", "과거 회신", "품질 검토회신", "품질팀", 1)]
    # 사내 문서는 지금 효력이 있는 판만 — 만료된 개정 B 는 질의응답이 쓰지 않으므로 목록에도 없다.
    assert [(d["doc_id"], d["revision"], d["date"], d["scope_kind"]) for d in body["documents"]] == [
        ("QS-12", "C", "2026-03-01", "company_wide")]
    assert "texts" not in case["documents"][0] and "다른 회사" not in response.text
    # 기준 시각을 주면 그때 열람 가능했던 기록만(3월 5일에는 품질 회신이 아직 없다).
    early = get(client, "/records", as_of="2025-03-05T00:00:00+09:00").json()
    assert [d["doc_id"] for d in early["cases"][0]["documents"]] == ["H03-INTAKE"] and early["documents"] == []


def test_case_and_document_carry_full_text_in_registered_order(client):
    detail = get(client, "/cases/H03").json()
    assert detail["case"]["case_id"] == "H03"
    intake, reply = detail["documents"]
    assert [(t["place"], t["section"], t["piece"], t["text"]) for t in intake["texts"]] == [
        ("L14", "접수 정보", "table_row", "항목: 수신 · 내용: 2025-03-04 10:00"),
        ("L15", "접수 정보", "table_row", "항목: 회신기한 · 내용: 3월 11일 17:00")]
    assert (reply["source_name"], reply["case_id"], reply["texts"][0]["evidence_id"][:2]) == ("H03-QA.md", "H03", "H-")
    one = get(client, "/document", doc_id="H03-QA", case_id="H03").json()
    assert one == reply
    standard = get(client, "/document", doc_id="QS-12").json()
    assert (standard["revision"], standard["texts"][0]["text"]) == ("C", "초도품 치수검사 시편은 로트당 5개로 한다.")
    assert get(client, "/document", doc_id="QS-12", revision="B").status_code == 404      # 만료된 판


def test_history_requires_scope_membership(client):
    assert get(client, "/records", actor="qa").status_code == 200           # 부서 담당도 그 사업부의 이력을 본다
    assert get(client, "/records", actor="other").status_code == 403
    assert get(client, "/records", actor="nobody").status_code == 401
    assert client.get("/api/v1/history/records", params=SCOPE).status_code == 401
    for path, params in (("/cases/H99", {}), ("/document", {"doc_id": "없는문서"}),
                         ("/document", {"doc_id": "H03-QA"})):              # 사례 문서는 case_id 로만
        response = get(client, path, **params)
        assert response.status_code == 404 and response.json()["error"]["code"] == "history_not_found"
    assert get(client, "/document").status_code == 422
