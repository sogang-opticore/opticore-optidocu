"""질의응답 HTTP — 권한 · 범위 · 근거 답 · 이번 RFQ 범위. 모델은 가짜 OpenAI 호환 서버(어댑터 경로), 임베딩은 해시."""
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from optidocu.a_pipeline.history import HistoryIndex
from optidocu.a_pipeline.state import WorkflowStore
from optidocu.b_pipeline import api as qa_api
from optidocu.backend.app import create_app
from optidocu.backend.config import Settings

from tests.unit.test_b_pipeline import HashEmbedder, record   # noqa: E402  (같은 가짜 임베딩)


def _reply(stage, payload):
    if stage == "B_interpret":
        return {"keywords": ["시편", "치수검사", "포장"], "topic": "company_rule"}
    wanted = [s["id"] for s in payload["sentences"] if "5개" in s["text"] or "박스" in s["text"]]
    if not wanted:
        return {"findings": [], "premise_ok": True, "status": "insufficient_evidence"}
    return {"findings": [{"sentence_ids": [i], "text": next(s["text"] for s in payload["sentences"] if s["id"] == i)}
                         for i in wanted], "premise_ok": True, "status": "answered"}


@pytest.fixture
def service(tmp_path, monkeypatch):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            stage = body["response_format"]["json_schema"]["name"]
            payload = json.loads(body["messages"][1]["content"])
            seen.append((stage, payload))
            content = json.dumps(_reply(stage, payload), ensure_ascii=False)
            data = json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": content}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name in ("OPTIDOCU_LLM_PROVIDER", "DEEPSEEK_API_KEY", "OPTIDOCU_LLM_API_KEY", "OPTIDOCU_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPTIDOCU_LLM_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}/v1")
    config = tmp_path / "directory.json"
    config.write_text(json.dumps({
        "scopes": [{"company": "가상전자", "division": "모듈", "owner": "owner",
                    "departments": {"품질팀": ["qa"], "구매팀": ["buyer"]}},
                   {"company": "다른회사", "division": "모듈", "owner": "other", "departments": {}}],
        "actor_tokens": {hashlib.sha256(s.encode()).hexdigest(): s for s in ("owner", "qa", "buyer", "other")}}))
    monkeypatch.setenv("OPTIDOCU_A_DIRECTORY", str(config))
    root = (tmp_path / "storage").resolve()
    settings = Settings(tmp_path, root, f"sqlite:///{root / 'state.db'}", api_token="web")
    with TestClient(create_app(settings)) as client:
        index = HistoryIndex(root / "a-history.sqlite3", embedder=HashEmbedder())
        index.register("가상전자", "모듈", [
            record("QS-12", "초도품 치수검사 시편은 로트당 5개로 한다.", revision="C", start="2026-03-01T00:00:00+09:00"),
            record("H03-QA", "품질팀은 초도품 성적서를 출하 전에 제출했다.", kind="historical_reply", case_id="H03",
                   department="품질팀")])
        monkeypatch.setattr(qa_api, "HistoryIndex", lambda path: HistoryIndex(path, embedder=HashEmbedder()))
        yield client, settings, seen
    server.shutdown()


def headers(actor):
    return {"Authorization": "Bearer web", "X-A-Actor-Key": actor}


def ask(client, actor, **body):
    return client.post("/api/v1/qa/ask", headers=headers(actor), json={"company": "가상전자", "division": "모듈", **body})


def test_answer_with_verbatim_citation_and_masked_names(service):
    client, _, seen = service
    response = ask(client, "qa", question="품질팀 기준으로 초도품 치수검사 시편은 몇 개인가요?")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "answered" and result["answer"].endswith("[1]")
    assert result["citations"][0]["quotes"] == ["초도품 치수검사 시편은 로트당 5개로 한다."]
    assert result["interpretation"]["translation"] == "" and [c["stage"] for c in result["calls"]] == ["B.answer"]
    assert result["model"]["provider"] == "local" and result["model"]["key_configured"] is False
    assert all("품질팀" not in json.dumps(payload, ensure_ascii=False) for _, payload in seen)


def test_scope_and_permissions(service):
    client, _, _ = service
    assert ask(client, "other", question="시편?").status_code == 403
    assert client.post("/api/v1/qa/ask", headers={"Authorization": "Bearer web"},
                       json={"company": "가상전자", "division": "모듈", "question": "x"}).status_code == 401
    assert ask(client, "qa", question="시편?", department="없는팀").status_code == 422
    assert ask(client, "qa", question="").status_code == 422
    model = client.get("/api/v1/qa/model", headers=headers("buyer")).json()
    assert model["provider"] == "local" and model["external"] is False


def test_current_rfq_scope_follows_workflow_visibility(service):
    client, settings, _ = service
    store = WorkflowStore(settings.storage_root)
    citation = {"chunk_id": "c1", "quote": "포장은 박스당 50개로 납품해 주세요.", "filename": "rfq.xlsx",
                "origins": [{"kind": "cells", "sheet": "요청", "cells": "A3:B3"}]}
    store.create({"intake_id": "11111111-1111-1111-1111-111111111111", "company": "가상전자", "division": "모듈",
                  "owner": "owner", "drawing_ids": [], "as_of": "2026-11-01T00:00:00+00:00", "revision": 0,
                  "stage": "A3.confirmed", "report": None, "updated_at": "2026-11-01T00:00:00+00:00",
                  "requirements": [{"requirement_id": "R001", "text": "포장 단위", "citations": [citation],
                                    "conflict_ids": []}],
                  "questions": [{"question_id": "Q001", "requirement_id": "R001", "question": "포장 단위?",
                                 "status": "confirmed", "primary_department": "구매팀", "support_departments": []}],
                  **{k: [] for k in ("trace", "events", "sources", "warnings", "drafts", "submissions",
                                     "submission_history", "requeries", "previous_reports")}})
    rfq = "11111111-1111-1111-1111-111111111111"
    owner = ask(client, "owner", question="이번 RFQ 의 포장 요구는?", rfq_id=rfq).json()
    rfq_citation = next(c for c in owner["citations"] if c["kind"] == "current_rfq")
    assert rfq_citation["place"] == "요청!A3:B3" and rfq_citation["quotes"] == [citation["quote"]]
    # 배정이 없는 부서에는 그 RFQ 의 고객 요구가 근거로 보이지 않는다(A 파이프라인 조회 권한과 같다)
    unassigned = ask(client, "qa", question="이번 RFQ 의 포장 요구는?", rfq_id=rfq).json()
    assert not any(r["kind"] == "current_rfq" for r in unassigned["retrieved"])
    assigned = ask(client, "buyer", question="이번 RFQ 의 포장 요구는?", rfq_id=rfq).json()
    assert any(r["kind"] == "current_rfq" for r in assigned["retrieved"])
    assert ask(client, "owner", question="x", rfq_id="22222222-2222-2222-2222-222222222222").status_code == 404
