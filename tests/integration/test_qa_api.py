"""질의응답 HTTP — 권한 · 검색 범위 세 갈래 · 근거 답 · 현재 RFQ 가 보이는 범위. 모델은 가짜 OpenAI 호환 서버, 임베딩은 해시."""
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
    if stage == "B_answer":                      # 과거 업무 이력만 — 지금까지의 입력 꼴(sentences)
        given = payload["sentences"]
    else:                                        # 현재 RFQ · 둘 다 — 출처별 묶음(current_rfq · history)
        given = payload["current_rfq"]["sentences"] + payload.get("history", {}).get("sentences", [])
    wanted = [s for s in given if "5개" in s["text"] or "박스" in s["text"]]
    findings = [{"sentence_ids": [s["id"]], "text": s["text"]} for s in wanted]
    reply = {"findings": findings, "premise_ok": True, "status": "answered" if wanted else "insufficient_evidence"}
    if stage != "B_answer":
        reply.update(on_topic=True, key_sentence_id=wanted[0]["id"] if wanted else None)
    if stage == "B_answer_both":                 # 둘 다 — 답도 출처별 칸으로
        del reply["findings"]
        reply.update(current_rfq=[f for f in findings if f["sentence_ids"][0].startswith("R")],
                     history=[f for f in findings if f["sentence_ids"][0].startswith("H")], comparison=[])
    return reply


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
        "scopes": [{"company": "가상전자", "division": "모듈", "owner": "owner", "owners": ["peer"],
                    "departments": {"품질팀": ["qa"], "구매팀": ["buyer"]}},
                   {"company": "다른회사", "division": "모듈", "owner": "other", "departments": {}}],
        "actor_tokens": {hashlib.sha256(s.encode()).hexdigest(): s for s in ("owner", "peer", "qa", "buyer", "other")}}))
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


RFQ = "11111111-1111-1111-1111-111111111111"


def workflow(settings, *, sources=()):
    citation = {"chunk_id": "c1", "quote": "포장은 박스당 50개로 납품해 주세요.", "filename": "rfq.xlsx",
                "origins": [{"kind": "cells", "sheet": "요청", "cells": "A3:B3"}]}
    WorkflowStore(settings.storage_root).create({
        "intake_id": RFQ, "company": "가상전자", "division": "모듈", "owner": "owner", "drawing_ids": [],
        "as_of": "2026-11-01T00:00:00+00:00", "revision": 0, "stage": "A3.confirmed", "report": None,
        "updated_at": "2026-11-01T00:00:00+00:00",
        "requirements": [{"requirement_id": "R001", "text": "포장 단위", "citations": [citation], "conflict_ids": []}],
        "questions": [{"question_id": "Q001", "requirement_id": "R001", "question": "포장 단위?", "status": "confirmed",
                       "primary_department": "구매팀", "support_departments": []}],
        "sources": list(sources),
        **{k: [] for k in ("trace", "events", "warnings", "drafts", "submissions", "submission_history", "requeries",
                           "previous_reports")}})
    return citation


def source(chunk_id, text, cells):
    return {"chunk_id": chunk_id, "document_id": "doc-1", "filename": "rfq.xlsx", "text": text, "role": "rfq",
            "origins": [{"kind": "cells", "sheet": "요청", "cells": cells}], "is_drawing": False, "kind": "paragraph",
            "section": [], "table_header": None, "locator": None}


def test_current_rfq_scope_follows_workflow_visibility(service):
    client, settings, _ = service
    citation = workflow(settings)
    owner = ask(client, "owner", question="이번 RFQ 의 포장 요구는?", rfq_id=RFQ).json()
    assert owner["scope"] == "rfq"                                   # RFQ 를 고르면 기본 범위는 현재 RFQ
    rfq_citation = next(c for c in owner["citations"] if c["kind"] == "current_rfq")
    assert rfq_citation["place"] == "요청!A3:B3" and rfq_citation["quotes"] == [citation["quote"]]
    assert all(c["origin"] == "current_rfq" for c in owner["citations"])
    # 배정이 없는 부서에는 그 RFQ 의 고객 요구가 근거로 보이지 않는다(A 파이프라인 조회 권한과 같다)
    unassigned = ask(client, "qa", question="이번 RFQ 의 포장 요구는?", rfq_id=RFQ).json()
    assert unassigned["status"] == "insufficient_evidence" and unassigned["retrieved"] == []
    assigned = ask(client, "buyer", question="이번 RFQ 의 포장 요구는?", rfq_id=RFQ).json()
    assert any(r["kind"] == "current_rfq" for r in assigned["retrieved"])
    assert ask(client, "owner", question="x", rfq_id="22222222-2222-2222-2222-222222222222").status_code == 404


@pytest.mark.parametrize("owner", ["owner", "peer"])
def test_three_scopes_search_separate_sources(service, owner):
    client, settings, seen = service
    workflow(settings, sources=[source("c1", "포장은 박스당 50개로 납품해 주세요.", "A3:B3"),
                                source("c2", "회신 기한은 12월 10일입니다.", "A5:B5")])
    assert ask(client, owner, question="x", scope="rfq").status_code == 422           # RFQ 없이 현재 RFQ 범위는 못 고른다
    assert ask(client, owner, question="x", scope="both").status_code == 422
    assert ask(client, owner, question="x", scope="everything", rfq_id=RFQ).status_code == 422
    # ① 과거 업무 이력만 — RFQ 를 골라도 현재 RFQ 원문은 넘기지 않는다
    history = ask(client, owner, question="초도품 치수검사 시편은 몇 개인가요?", rfq_id=RFQ, scope="history").json()
    assert history["scope"] == "history" and history["status"] == "answered"
    assert all(c["origin"] == "history" for c in history["citations"])
    stage, payload = seen[-1]
    assert stage == "B_answer" and "current_rfq" not in payload and "박스당" not in json.dumps(payload, ensure_ascii=False)
    # ③ 현재 RFQ 만 — 과거 업무 이력은 넘기지 않는다. 주관 담당은 원문 전체에서 찾는다
    rfq = ask(client, owner, question="포장은 박스당 몇 개인가요?", rfq_id=RFQ, scope="rfq").json()
    assert rfq["status"] == "answered" and [c["origin"] for c in rfq["citations"]] == ["current_rfq"]
    assert rfq["citations"][0]["document_id"] == "doc-1" and rfq["citations"][0]["origins"][0]["cells"] == "A3:B3"
    stage, payload = seen[-1]
    assert stage == "B_answer_rfq" and "history" not in payload and "시편" not in json.dumps(payload, ensure_ascii=False)
    deadline = ask(client, owner, question="회신 기한은 언제인가요?", rfq_id=RFQ, scope="rfq").json()
    assert any("회신 기한" in r["text"] for r in deadline["retrieved"])
    # 부서 담당은 자기에게 배정된 고객 요구가 인용한 조각(c1)만 — 배정 밖 조각(c2)은 검색되지 않는다
    buyer = ask(client, "buyer", question="회신 기한은 언제인가요?", rfq_id=RFQ, scope="rfq").json()
    assert not any("회신 기한" in r["text"] for r in buyer["retrieved"])
    # ② 둘 다 — 따로 찾아 출처별 묶음으로 넘기고, 인용마다 출처가 남는다
    both = ask(client, owner, question="초도품 시편과 포장 박스 기준은?", rfq_id=RFQ, scope="both").json()
    stage, payload = seen[-1]
    assert stage == "B_answer_both" and all(s["id"].startswith("R") for s in payload["current_rfq"]["sentences"])
    assert payload["history"]["sentences"] and all(s["id"].startswith("H") for s in payload["history"]["sentences"])
    assert {c["origin"] for c in both["citations"]} == {"current_rfq", "history"}
    assert both["findings"][0]["origins"] == ["current_rfq"] and both["findings"][-1]["origins"] == ["history"]
    assert both["retrieval"]["top_k"] == {"history": 3, "rfq": 6}


def test_retrieve_only_and_settings(service, monkeypatch):
    client, settings, seen = service
    workflow(settings, sources=[source("c1", "포장은 박스당 50개로 납품해 주세요.", "A3:B3"),
                                source("c2", "회신 기한은 12월 10일입니다.", "A5:B5")])
    body = {"company": "가상전자", "division": "모듈", "question": "포장은 박스당 몇 개인가요?", "rfq_id": RFQ, "scope": "both"}
    found = client.post("/api/v1/qa/retrieve", headers=headers("owner"), json=body)
    assert found.status_code == 200, found.text
    chunks = found.json()["chunks"]
    assert {c["origin"] for c in chunks} == {"current_rfq", "history"} and seen == []    # 모델을 부르지 않는다
    assert all(c["members"] and "rank" in c for c in chunks)
    one = client.post("/api/v1/qa/retrieve", headers=headers("owner"),
                      json={**body, "scope": "rfq", "params": {"rfq": {"top_k": 1, "rrf_k": 10}}}).json()
    assert len(one["chunks"]) == 1 and one["retrieval"]["rfq"]["rrf_k"] == 10
    bad = client.post("/api/v1/qa/retrieve", headers=headers("owner"), json={**body, "params": {"rfq": {"top_k": 0}}})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_retrieval_settings"
    assert client.post("/api/v1/qa/retrieve", headers=headers("other"), json=body).status_code == 403
    shown = client.get("/api/v1/qa/settings", headers=headers("qa")).json()
    assert shown["default_scope"] == "rfq" and shown["both"] == {"history_top_k": 3, "rfq_top_k": 6}
    assert shown["rfq"]["table_atomic"] is True and set(shown["scopes"]) == {"history", "rfq", "both"}
    monkeypatch.setenv("OPTIDOCU_QA_HISTORY_TOP_K", "2")
    assert client.get("/api/v1/qa/settings", headers=headers("qa")).json()["history"]["top_k"] == 2
    monkeypatch.setenv("OPTIDOCU_QA_HISTORY_TOP_K", "zero")
    assert client.get("/api/v1/qa/settings", headers=headers("qa")).status_code == 503
