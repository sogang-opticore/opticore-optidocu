"""A1 접수 → A2 → A3 → A4 → A5 → 초안 수정 → 최종 승인 → 대응표 · 내보내기를 한 번에, 공급자 어댑터의 HTTP 경로로.

모델은 가짜 OpenAI 호환 서버다(키 없이 도는 자가 모델 갈래와 같은 통신). 단계 이름은 어댑터가 JSON Schema 이름으로
보내므로 서버가 그것을 보고 단계별 정해 둔 답을 돌려준다. 실제 모델 품질이 아니라 배선 · 상태 전이 · 산출물을 본다.
"""
import hashlib
import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from optidocu.backend.app import create_app
from optidocu.backend.config import Settings

RFQ = ("# 견적 요청\n\n품번 K-210 초도품의 치수검사 시편 수량을 회신해 주십시오.\n").encode()


def _answer(stage: str, payload: dict) -> dict:
    if stage == "A2_extract":
        source = next(s for s in payload["sources"] if "시편" in s["text"])
        return {"items": [{"text": "초도품 치수검사 시편 수량 회신", "kind": "requirement",
                           "citation": {"source_id": source["id"], "quote": "품번 K-210 초도품의 치수검사 시편 수량을 회신해 주십시오."}}]}
    if stage == "A3_questions":
        return {"questions": [{"requirement_id": "R001", "question": "초도품 치수검사 시편은 몇 개입니까?",
                               "review_points": [{"kind": "customer", "requirement_id": "R001", "text": "시편 수량",
                                                  "reason": "고객 원문 요청", "source_requirement_ids": []}]}]}
    if stage == "A3_route":
        return {"primary_department": None, "support_departments": [], "evidence_ids": [], "rationale": "이력 없음"}
    if stage == "A4_draft":
        return {"statements": [], "open_questions": ["검사 가능한 시편 수량은?"]}
    if stage == "A5_coverage":
        return {"points": [{"point_id": p["point_id"], "status": "answered", "quotes": [payload["answer"]],
                            "reason": "담당자 직접 제출"} for p in payload["points"]]}
    if stage == "A5_compare":
        return {"groups": [{"question_id": payload["claims"][0]["question_id"], "relationship": "single",
                            "claims": [{"claim_id": "C1", "polarity": "affirmed", "condition_quote": ""}],
                            "customer_suitable": True, "reason": "담당자 확인", "requery": ""}]}
    if stage == "A5_compose":
        return {"lines": [{"group_id": "G1", "claim_ids": ["C1"]}]}
    raise AssertionError(stage)


@pytest.fixture
def fake_llm(monkeypatch):
    stages = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            stage = body["response_format"]["json_schema"]["name"]
            stages.append(stage)
            content = json.dumps(_answer(stage, json.loads(body["messages"][1]["content"])), ensure_ascii=False)
            data = json.dumps({"id": "x", "model": body["model"], "usage": {"prompt_tokens": 1, "completion_tokens": 1,
                                                                          "total_tokens": 2},
                               "choices": [{"finish_reason": "stop", "message": {"content": content}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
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
    yield stages
    server.shutdown()


def token(actor):
    return {"Authorization": "Bearer web", "X-A-Actor-Key": actor}


def test_rfq_runs_from_intake_to_approved_export(tmp_path, monkeypatch, fake_llm):
    config = tmp_path / "directory.json"
    config.write_text(json.dumps({
        "scopes": [{"company": "가상회사", "division": "부품", "owner": "owner", "owners": ["initiator", "approver"],
                    "departments": {"시험실": ["lab", "initiator"]}}],
        "actor_tokens": {hashlib.sha256(s.encode()).hexdigest(): s for s in ("owner", "lab", "initiator", "approver")}}))
    monkeypatch.setenv("OPTIDOCU_A_DIRECTORY", str(config))
    root = tmp_path / "storage"
    with TestClient(create_app(Settings(tmp_path, root, f"sqlite:///{root / 'state.db'}", api_token="web"))) as c:
        intake = c.post("/api/v1/rfqs", files={"rfq": ("request.md", RFQ)}, headers=token("owner")).json()
        url = f"/api/v1/rfqs/{intake['id']}/a-pipeline"
        state = c.post(url, headers=token("initiator"), json={"company": "가상회사", "division": "부품"}).json()
        assert state["owner"] == "initiator"

        def step(path, actor="owner", **fields):
            nonlocal state
            response = c.post(url + path, headers=token(actor), json={"expected_revision": state["revision"], **fields})
            assert response.status_code == 200, (path, response.text)
            state = response.json()

        step("/a2")
        assert state["requirements"][0]["citations"][0]["quote"].startswith("품번 K-210")
        step("/a3/propose")
        step("/a3/confirm", "approver", decisions=[{"question_id": "Q001", "primary_department": "시험실"}])
        assert state["questions"][0]["confirmed_by"] == "approver"
        slot = {"question_id": "Q001", "department": "시험실"}
        step("/a4/draft", "lab", **slot)
        step("/a4/submit", "initiator", **slot, answer="초도품 치수검사 시편은 7개입니다.")
        assert state["submissions"][0]["submitted_by"] == "initiator"
        step("/a5")
        assert state["report"]["status"] == "ready_for_review"
        assert state["report"]["customer_items"][0]["released_claims"][0]["text"] == "초도품 치수검사 시편은 7개입니다."

        # 주관 담당이 회신 글을 고친다 — 근거에 없는 수치는 경고(저장은 된다)
        step("/a5/edit", customer_draft="요청하신 검토 결과입니다.\n초도품 치수검사 시편은 9개입니다.")
        warnings = state["report"]["owner_edit"]["warnings"]
        assert any("9" in w for w in warnings) and any("빠졌" in w for w in warnings)
        step("/a5/edit", customer_draft="요청하신 검토 결과입니다.\n초도품 치수검사 시편은 7개입니다.")
        assert state["report"]["owner_edit"]["warnings"] == []
        assert state["report"]["owner_edit"]["edited_by"] == "owner"
        step("/a5/decision", "approver", decision="approve_final")
        final = state["report"]["final_reply"]
        assert final["approved_by"] == state["events"][-1]["actor"] == "approver"
        assert final["edited"] and final["sha256"] == hashlib.sha256(final["text"].encode()).hexdigest()
        assert c.post(url + "/a5/edit", headers=token("owner"),
                      json={"expected_revision": state["revision"], "customer_draft": "x"}).status_code == 409

        matrix = c.get(url + "/a5/matrix", headers=token("approver")).json()
        row = matrix["rows"][0]
        assert matrix["final"] and row["status_label"] == "확인됨" and row["departments"] == ["시험실"]
        assert row["citations"][0]["filename"] == "request.md" and row["citations"][0]["location"]
        assert c.get(url + "/a5/matrix", headers=token("lab")).status_code == 403

        book = c.get(url + "/a5/export?format=xlsx", headers=token("initiator"))
        assert book.status_code == 200 and "final" in book.headers["content-disposition"]
        from openpyxl import load_workbook
        sheets = load_workbook(io.BytesIO(book.content))
        assert sheets["대응표"]["A2"].value == "R001" and "7개" in sheets["대응표"]["F2"].value
        assert any("7개" in (r[1] or "") for r in sheets["회신 초안"].iter_rows(values_only=True))
        word = c.get(url + "/a5/export?format=docx", headers=token("owner"))
        document = zipfile.ZipFile(io.BytesIO(word.content)).read("word/document.xml").decode()
        assert "최종 승인" in document and "초도품 치수검사 시편은 7개입니다." in document
        assert c.get(url + "/a5/export?format=pdf", headers=token("owner")).status_code == 422

        listed = c.get("/api/v1/a-pipeline/workflows", headers=token("owner")).json()["workflows"][0]
        assert listed["closed"] and listed["owner_decision"] == "approve_final"
    assert {"A2_extract", "A3_questions", "A4_draft", "A5_coverage", "A5_compare", "A5_compose"} <= set(fake_llm)
    assert all(entry["provider"] == "local" for entry in state["trace"] if "provider" in entry)
