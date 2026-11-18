import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from optidocu.a_pipeline import api
from optidocu.backend.app import create_app
from optidocu.backend.config import Settings


def token(actor):
    return {"Authorization": "Bearer web", "X-A-Actor-Key": actor}


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    config = tmp_path / "directory.json"
    names = ("owner", "reviewer", "observer", "outside")
    config.write_text(json.dumps({
        "scopes": [{"company": "A", "division": "B", "owner": "owner",
                    "departments": {"Lab": ["reviewer"], "Plans": ["observer"]}},
                   {"company": "Other", "division": "B", "owner": "outside", "departments": {}}],
        "actor_tokens": {hashlib.sha256(s.encode()).hexdigest(): s for s in names}}))
    monkeypatch.setenv("OPTIDOCU_A_DIRECTORY", str(config))
    root = tmp_path / "storage"
    settings = Settings(tmp_path, root, f"sqlite:///{root / 'state.db'}", api_token="web")
    with TestClient(create_app(settings)) as c:
        intake = c.post("/api/v1/rfqs", files={"rfq": ("test.md", b"# Request\n\nCheck the samples.\n")},
                        headers=token("owner")).json()
        url = "/api/v1/rfqs/" + intake["id"] + "/a-pipeline"
        yield c, url, settings


class ScriptedModel:
    count = 0

    def __init__(self):
        self.trace = []

    def complete(self, stage, prompt, payload, schema):
        type(self).count += 1
        self.trace.append({"stage": stage, "status": "ok"})
        if stage == "A2.extract":
            source = next(s for s in payload["sources"] if "Check" in s["text"])
            data = {"items": [{"text": "시편 검토", "kind": "requirement",
                               "citation": {"source_id": source["id"], "quote": "Check the samples."}}]}
        elif stage == "A3.questions":
            data = {"questions": [{"requirement_id": "R001", "question": "시편 승인 여부?"}]}
        elif stage == "A3.route":
            data = {"primary_department": None, "support_departments": [], "evidence_ids": [], "rationale": "이력 없음"}
        elif stage == "A4.draft":
            data = {"statements": [], "open_questions": ["검토 수량은?"]}
        elif stage == "A5.compare":
            data = {"groups": [{"question_id": "Q001", "relationship": "single", "claims": [
                {"claim_id": "C1", "polarity": "affirmed", "condition_quote": ""}],
                "customer_suitable": True, "reason": "담당자 확인", "requery": ""}]}
        elif stage == "A5.compose":
            data = {"lines": [{"group_id": "G1", "claim_ids": ["C1"]}]}
        else:
            raise AssertionError(stage)
        return schema.model_validate(data)


def test_http_roles_retries_requery_and_restart(workflow, monkeypatch):
    c, url, settings = workflow
    monkeypatch.setattr(api, "ModelClient", ScriptedModel)
    def call(suffix, actor="owner", **fields):
        return c.post(url + suffix, headers=token(actor), json=fields)
    state = call("", company="A", division="B").json()
    assert state["revision"] == 0
    assert c.get(url, headers=token("outside")).status_code == 403
    assert c.get(url, headers={"Authorization": "Bearer web"}).status_code == 401
    assert c.post(url + "/a2", json={"expected_revision": 0}, headers={"X-A-Actor-Key": "owner"}).status_code == 401
    assert call("/a2", "reviewer", expected_revision=0).status_code == 403

    def advance(suffix, actor="owner", **data):
        nonlocal state
        response = call(suffix, actor, expected_revision=state["revision"], **data)
        assert response.status_code == 200, response.text
        state = response.json()

    advance("/a2")
    count = ScriptedModel.count
    assert call("/a2", expected_revision=0).json()["revision"] == 1
    assert ScriptedModel.count == count
    assert call("/a3/propose", expected_revision=0).status_code == 409
    advance("/a3/propose")
    advance("/a3/confirm", decisions=[{"question_id": "Q001", "primary_department": "Lab"}])
    slot = {"question_id": "Q001", "department": "Lab"}
    assert c.get(url, headers=token("observer")).json()["questions"] == []
    advance("/a4/draft", "reviewer", **slot)
    assert "sources" not in state and "trace" not in state
    advance("/a5")
    assert state["report"]["items"][0]["missing_departments"] == ["Lab"]
    advance("/a5/decision", decision="wait_for_replies")
    assert call("/a4/submit", **slot, expected_revision=state["revision"], answer="회신").status_code == 403
    advance("/a4/submit", "reviewer", **slot, answer="측정 완료.")
    advance("/a5")
    assert state["report"]["status"] == "ready_for_review"
    assert state["previous_reports"][0]["owner_decision"]["decision"] == "wait_for_replies"
    advance("/a5/requery", **slot, message="측정 수치를 넣어 주세요.")
    assert not state["submissions"] and state["submission_history"][0]["submitted_by"] == "reviewer"
    advance("/a4/draft", "reviewer", **slot)
    assert "측정 수치" in state["drafts"][0]["question"]
    advance("/a4/submit", "reviewer", **slot, answer="시편 7개를 측정 완료했습니다.")
    advance("/a5")
    advance("/a5/decision", decision="approve_final")
    assert "7개" in state["report"]["customer_draft"]
    assert call("/a5", expected_revision=state["revision"]).status_code == 409
    with TestClient(create_app(settings)) as other:
        assert state == other.get(url, headers=token("owner")).json()
