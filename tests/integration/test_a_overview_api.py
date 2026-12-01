"""Screen reads across intakes: the actor's scopes, the actor's workflow list, and CORS for a separate frontend."""
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from optidocu.a_pipeline import api
from optidocu.backend.app import create_app
from optidocu.backend.config import Settings

NAMES = ("owner", "reviewer", "observer", "both", "outside", "nobody")


def token(actor):
    return {"Authorization": "Bearer web", "X-A-Actor-Key": actor}


@pytest.fixture
def client(tmp_path, monkeypatch):
    config = tmp_path / "directory.json"
    config.write_text(json.dumps({
        "scopes": [{"company": "A", "division": "B", "owner": "owner",
                    "departments": {"Lab": ["reviewer", "both"], "Plans": ["observer", "both"]}},
                   {"company": "Other", "division": "B", "owner": "outside", "departments": {"Lab": ["reviewer"]}}],
        "actor_tokens": {hashlib.sha256(s.encode()).hexdigest(): s for s in NAMES}}))
    monkeypatch.setenv("OPTIDOCU_A_DIRECTORY", str(config))
    root = tmp_path / "storage"
    settings = Settings(tmp_path, root, f"sqlite:///{root / 'state.db'}", api_token="web")
    with TestClient(create_app(settings)) as c:
        yield c, settings


def start(c, company, owner):
    intake = c.post("/api/v1/rfqs", files={"rfq": ("rfq.md", b"# Request\n\nCheck the samples.\n")},
                    headers=token(owner)).json()
    response = c.post(f"/api/v1/rfqs/{intake['id']}/a-pipeline", headers=token(owner),
                      json={"company": company, "division": "B"})
    assert response.status_code == 200, response.text
    return response.json()


def test_me_lists_the_actor_scopes_and_department_choices(client):
    c, _ = client
    def me(actor):
        response = c.get("/api/v1/a-pipeline/me", headers=token(actor))
        assert response.status_code == 200, response.text
        return response.json()
    assert me("owner") == {"actor": "owner", "scopes": [
        {"company": "A", "division": "B", "is_owner": True, "departments": ["Lab", "Plans"], "my_departments": []}]}
    assert me("reviewer")["scopes"] == [
        {"company": "A", "division": "B", "is_owner": False, "departments": ["Lab"], "my_departments": ["Lab"]},
        {"company": "Other", "division": "B", "is_owner": False, "departments": ["Lab"], "my_departments": ["Lab"]}]
    assert me("both")["scopes"][0]["my_departments"] == ["Lab", "Plans"]
    assert me("nobody") == {"actor": "nobody", "scopes": []}
    assert c.get("/api/v1/a-pipeline/me", headers={"Authorization": "Bearer web"}).status_code == 401
    assert c.get("/api/v1/a-pipeline/me", headers={**token("owner"), "Authorization": "Bearer x"}).status_code == 401
    assert c.get("/api/v1/a-pipeline/me", headers=token("unknown")).status_code == 401


def test_workflows_show_only_the_actor_work_and_what_waits_for_a_reply(client):
    c, settings = client
    first = start(c, "A", "owner")
    other = start(c, "Other", "outside")
    def listed(actor):
        response = c.get("/api/v1/a-pipeline/workflows", headers=token(actor))
        assert response.status_code == 200, response.text
        return response.json()["workflows"]

    [row] = listed("owner")
    assert row == {"intake_id": first["intake_id"], "company": "A", "division": "B", "revision": 0, "stage": "A1",
                   "updated_at": first["updated_at"], "is_owner": True, "my_departments": [], "closed": False,
                   "report_status": None, "owner_decision": None, "pending_replies": []}
    assert listed("reviewer") == []                      # nothing is assigned to a department before A3 confirmation
    assert [r["intake_id"] for r in listed("outside")] == [other["intake_id"]]

    # Lab answered the customer point; Plans owes the same point (with an open requery) and an advisory point.
    points = [{"point_id": "Q001-P01", "kind": "customer", "requirement_id": "R001", "text": "시편 검토",
               "reason": "고객 요청", "responsible_departments": ["Lab", "Plans"]},
              {"point_id": "Q001-P02", "kind": "advisory", "requirement_id": "R001", "text": "치구 준비",
               "reason": "준비 사항", "responsible_departments": ["Plans"]}]
    def assign(snapshot):
        snapshot.update(stage="A4", requirements=[{"requirement_id": "R001", "text": "시편 검토", "citations": []}],
                        questions=[{"question_id": "Q001", "requirement_id": "R001", "question": "시편 검토?",
                                    "status": "confirmed", "primary_department": "Lab",
                                    "support_departments": ["Plans"], "review_points": points}],
                        submissions=[{"question_id": "Q001", "department": "Lab", "target_point_ids": ["Q001-P01"],
                                      "answer": "7개", "submitted_by": "reviewer", "status": "submitted"}],
                        requeries=[{"question_id": "Q001", "department": "Plans", "point_id": "Q001-P01",
                                    "message": "수량 근거", "status": "open"}],
                        report={"status": "interim", "owner_decision": None})
    store = api.WorkflowStore(settings.storage_root)
    store.mutate(first["intake_id"], 0, "seed", "owner", {}, lambda _: None, assign, [])

    plans = [{"question_id": "Q001", "point_id": "Q001-P01", "kind": "customer", "department": "Plans",
              "requery_open": True},
             {"question_id": "Q001", "point_id": "Q001-P02", "kind": "advisory", "department": "Plans",
              "requery_open": False}]
    [row] = listed("owner")
    assert (row["stage"], row["revision"], row["report_status"], row["pending_replies"]) == ("A4", 1, "interim", plans)
    [row] = listed("observer")
    assert (row["is_owner"], row["my_departments"], row["pending_replies"]) == (False, ["Plans"], plans)
    assert row["report_status"] is None and row["owner_decision"] is None   # the report stays with the owner
    rows = listed("reviewer")                            # Lab sees its RFQ with nothing left; Other/B has no assignment
    assert [(r["intake_id"], r["pending_replies"]) for r in rows] == [(first["intake_id"], [])]

    def approve(snapshot):
        snapshot["report"] = {"status": "ready_for_review", "owner_decision": {"decision": "approve_final"}}
    store.mutate(first["intake_id"], 1, "seed", "owner", {}, lambda _: None, approve, [])
    [row] = listed("owner")
    assert (row["closed"], row["owner_decision"], row["pending_replies"]) == (True, "approve_final", [])
    [row] = listed("observer")
    assert (row["closed"], row["owner_decision"], row["pending_replies"]) == (True, None, [])

    later = start(c, "A", "owner")
    assert [r["intake_id"] for r in listed("owner")] == [later["intake_id"], first["intake_id"]]


def test_common_owners_are_scoped_and_revocable_on_existing_workflows(client):
    c, settings = client
    state = start(c, "A", "owner")
    path = f"/api/v1/rfqs/{state['intake_id']}/a-pipeline"
    config = settings.repository_root / "directory.json"
    data = json.loads(config.read_text())
    scope = data["scopes"][0]
    del scope["owner"]
    scope["owners"] = ["reviewer", "both"]
    config.write_text(json.dumps(data))
    assert c.get("/api/v1/a-pipeline/me", headers=token("both")).json()["scopes"] == [
        {"company": "A", "division": "B", "is_owner": True, "departments": ["Lab", "Plans"],
         "my_departments": ["Lab", "Plans"]}]
    assert start(c, "A", "both")["owner"] == "both"
    assert c.get(path, headers=token("reviewer")).json()["owner"] == "owner"
    assert c.get(path, headers=token("owner")).status_code == 403
    assert c.get(path, headers=token("outside")).status_code == 403


@pytest.mark.parametrize("invalid", ["reviewer", ["reviewer", None]])
def test_malformed_owner_list_fails_closed(client, invalid):
    c, settings = client
    config = settings.repository_root / "directory.json"
    data = json.loads(config.read_text())
    data["scopes"][0]["owners"] = invalid
    config.write_text(json.dumps(data))
    response = c.get("/api/v1/a-pipeline/me", headers=token("reviewer"))
    assert response.status_code == 503 and response.json()["error"]["code"] == "directory_invalid"


def test_a_second_entry_for_the_same_division_is_refused_everywhere(client):
    # The list once took the last entry while the RFQ view took the first: a second owner registered for
    # the same company and division would have seen RFQs and pending replies it cannot open.
    c, settings = client
    started = start(c, "A", "owner")
    config = settings.repository_root / "directory.json"
    data = json.loads(config.read_text())
    data["scopes"].append({"company": "A", "division": "B", "owner": "intruder", "departments": {}})
    data["actor_tokens"][hashlib.sha256(b"intruder").hexdigest()] = "intruder"
    config.write_text(json.dumps(data))
    for actor, path in [("intruder", "/api/v1/a-pipeline/workflows"), ("intruder", "/api/v1/a-pipeline/me"),
                        ("intruder", f"/api/v1/rfqs/{started['intake_id']}/a-pipeline"),
                        ("owner", "/api/v1/a-pipeline/workflows")]:
        response = c.get(path, headers=token(actor))
        assert response.status_code == 503, (actor, path, response.text)
        assert response.json()["error"]["code"] == "directory_invalid"
    data["scopes"][-1]["owner"] = "owner"                  # an exact copy of the entry is refused as well
    config.write_text(json.dumps(data))
    assert c.get("/api/v1/a-pipeline/workflows", headers=token("owner")).status_code == 503


def test_cors_allows_only_the_configured_frontend(tmp_path):
    origin = "http://localhost:5173"
    preflight = {"Origin": origin, "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "authorization,content-type,x-a-actor-key"}
    allowed = Settings(tmp_path, tmp_path / "a", "sqlite:///:memory:", cors_origins=(origin,))
    with TestClient(create_app(allowed)) as c:
        response = c.options("/api/v1/rfqs/00000000-0000-0000-0000-000000000000/a-pipeline/a2", headers=preflight)
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert "x-a-actor-key" in response.headers["access-control-allow-headers"].lower()
        response = c.get("/api/v1/rfqs", headers={"Origin": origin})
        assert response.headers["access-control-allow-origin"] == origin
        assert "content-disposition" in response.headers["access-control-expose-headers"].lower()
        refused = c.options("/api/v1/rfqs", headers={**preflight, "Origin": "http://evil.example"})
        assert "access-control-allow-origin" not in refused.headers
    with TestClient(create_app(Settings(tmp_path, tmp_path / "b", "sqlite:///:memory:"))) as c:
        assert "access-control-allow-origin" not in c.get("/api/v1/rfqs", headers={"Origin": origin}).headers


def test_cors_origins_come_from_a_comma_separated_variable(monkeypatch):
    monkeypatch.setenv("OPTIDOCU_CORS_ORIGINS", " http://localhost:5173 , ,https://opticore.example ")
    assert Settings.from_env().cors_origins == ("http://localhost:5173", "https://opticore.example")
    monkeypatch.delenv("OPTIDOCU_CORS_ORIGINS")
    assert Settings.from_env().cors_origins == ()
