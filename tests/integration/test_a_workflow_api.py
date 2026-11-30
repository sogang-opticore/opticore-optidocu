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
            data = {"questions": [{"requirement_id": "R001", "question": "시편 승인 여부?",
                                   "review_points": [{"kind": "customer", "requirement_id": "R001", "text": "시편 검토",
                                                      "reason": "고객 원문 요청", "source_requirement_ids": []}]}]}
        elif stage == "A3.route":
            data = {"primary_department": None, "support_departments": [], "evidence_ids": [], "rationale": "이력 없음"}
        elif stage == "A4.draft":
            data = {"statements": [], "open_questions": ["검토 수량은?"]}
        elif stage == "A5.coverage":
            data = {"points": [{"point_id": p["point_id"], "status": "answered",
                                "quotes": [payload["answer"]], "reason": "담당자 직접 제출"} for p in payload["points"]]}
        elif stage == "A5.compare":
            data = {"groups": [{"question_id": payload["claims"][0]["question_id"], "relationship": "single", "claims": [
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


def test_requery_only_reopens_one_point_and_preserves_other_department_work(workflow, monkeypatch):
    c, url, settings = workflow
    state = c.post(url, headers=token("owner"), json={"company": "A", "division": "B"}).json()

    def post(path, actor="owner", status=200, **fields):
        nonlocal state
        response = c.post(url + path, headers=token(actor), json={"expected_revision": state["revision"], **fields})
        assert response.status_code == status, response.text
        if status == 200:
            state = response.json()

    # A previously submitted aggregate reply covered two requested points. A5 found that the
    # department confirmed capacity but omitted lead time. Check exact state transitions over HTTP.
    store = api.WorkflowStore(settings.storage_root)
    qid, dep = "Q001", "Lab"
    slot = {"question_id": qid, "department": dep}
    capacity, lead = "Q001-P01", "Q001-P02"
    points = [{"point_id": pid, "kind": "customer", "text": text, "responsible_departments": [dep],
               "requirement_id": req, "source_requirement_ids": [req], "reason": "고객 요청"}
              for pid, text, req in [(capacity, "측정 가능 수량", "R1"), (lead, "가장 이른 납기", "R2")]]
    question = {**slot, "question": "수량과 납기를 검토해 주세요.", "status": "confirmed", "requirement_id": "R1",
                "primary_department": dep, "support_departments": [], "review_points": points}
    def seed(snapshot):
        snapshot.update(questions=[question], stage="A5",
                        requirements=[{"requirement_id": k, "text": k, "citations": [], "conflict_ids": []}
                                      for k in ("R1", "R2")],
                        submissions=[{**slot, "answer": "시편은 7개입니다.", "submitted_by": "reviewer"}],
                        report={"status": "interim", "generated_revision": 1, "requery_targets": [
                            {**slot, "point_id": lead, "requirement_id": "R2", "message": "납기를 확인해 주세요."}]})
    state = store.mutate(state["intake_id"], 0, "seed", "owner", {}, lambda _: None, seed, [])
    monkeypatch.setattr(api, "ModelClient", ScriptedModel)
    post("/a5/requery", status=409, **slot, point_id=capacity, message="이미 답한 수량")
    post("/a5/requery", **slot, point_id=lead, message="납기를 확인해 주세요.")
    assert state["submissions"] == [{**state["submission_history"][0], "target_point_ids": [capacity]}]
    assert state["previous_reports"][0]["requery_targets"][0]["point_id"] == lead
    post("/a5/requery", status=409, **slot, point_id=capacity, message="최신 보고서에서 이미 확정됨")
    post("/a4/draft", "reviewer", **slot, point_id=lead)
    assert state["drafts"][-1]["point_id"] == lead
    assert "측정 가능 수량" not in state["drafts"][-1]["question"]
    post("/a4/submit", "observer", status=403, **slot, point_id=lead, answer="다음 주 출하 가능합니다.")
    post("/a4/submit", "reviewer", **slot, point_id=lead, answer="다음 주 출하 가능합니다.")
    assert [(s["target_point_ids"], s["answer"]) for s in state["submissions"]] == [
        ([capacity], "시편은 7개입니다."), ([lead], "다음 주 출하 가능합니다.")]
    assert state["requeries"][0]["status"] == "answered"
    post("/a5/requery", status=409, **slot, point_id=lead, message="이미 처리한 제안을 다시 사용")


def test_existing_unsigned_report_must_be_checked_again_before_final_approval(workflow):
    client, url, settings = workflow
    state = client.post(url, headers=token("owner"), json={"company": "A", "division": "B"}).json()
    store = api.WorkflowStore(settings.storage_root)
    def legacy(snapshot):
        snapshot["report"] = {"status": "ready_for_review", "owner_options": ["approve_final"], "owner_decision": None}
    state = store.mutate(state["intake_id"], 0, "legacy", "owner", {}, lambda _: None, legacy, [])
    blocked = client.post(url + "/a5/decision", headers=token("owner"),
                          json={"expected_revision": state["revision"], "decision": "approve_final"})
    assert blocked.status_code == 409
    assert client.get(url, headers=token("owner")).json()["report"]["owner_decision"] is None


def test_a2_review_queue_persists_without_routing_unverified_text(workflow, monkeypatch):
    class MixedModel(ScriptedModel):
        def complete(self, stage, prompt, payload, schema):
            if stage == "A2.extract":
                sid = next(s["id"] for s in payload["sources"] if "Check" in s["text"])
                cite = {"source_id": sid, "quote": "Check the samples."}
                return schema.model_validate({"items": [
                    {"text": "시편 검토", "kind": "requirement", "citation": cite},
                    {"text": "시편 123개", "kind": "requirement", "citation": cite}]})
            return super().complete(stage, prompt, payload, schema)

    monkeypatch.setattr(api, "ModelClient", MixedModel)
    client, url, _ = workflow
    def post(action, rev=None, **data):
        if rev is not None:
            data["expected_revision"] = rev
        response = client.post(url + action, json=data, headers=token("owner"))
        assert response.status_code == 200, response.text
        return response.json()
    post("", company="A", division="B")
    state = post("/a2", 0)
    assert [r["text"] for r in state["requirements"]] == ["시편 검토"]
    assert state["warnings"][0]["text"] == "시편 123개"
    assert client.get(url, headers=token("owner")).json()["warnings"] == state["warnings"]
    assert post("/a3/propose", 1)["questions"][0]["requirement_id"] == "R001"


@pytest.mark.parametrize(("scenario", "expected"), [
    ("drawing-note", "ready_for_review"),
    ("covered", "ready_for_review"),
    ("different-clause", "interim"),
    ("unknown-source", "interim"),
    ("explicit-drawing-request", "interim"),
    ("partial-quote", "interim"),
    ("invalid-request", "interim"),
    ("linked-dimension", "interim"),
    ("coordinate-row", "ready_for_review"),
    ("mail-as-reference", "interim"),
    ("unreadable-file", "interim"),
    ("another-candidate", "interim"),
    ("unanswered", "interim"),
])
def test_owner_review_release_boundary(workflow, monkeypatch, scenario, expected):
    """Replay the same signed reply and pending source evidence through the public API."""
    monkeypatch.setattr(api, "ModelClient", ScriptedModel)
    client, url, settings = workflow
    state = client.post(url, headers=token("owner"), json={"company": "A", "division": "B"}).json()

    def post(action, actor="owner", **body):
        return client.post(url + action, headers=token(actor), json={"expected_revision": state["revision"], **body})

    for action, body in [("/a2", {}), ("/a3/propose", {}),
                         ("/a3/confirm", {"decisions": [{"question_id": "Q001", "primary_department": "Lab"}]})]:
        response = post(action, **body)
        assert response.status_code == 200, response.text
        state = response.json()
    if scenario != "unanswered":
        slot = {"question_id": "Q001", "department": "Lab"}
        state = post("/a4/draft", "reviewer", **slot).json()
        submitted = post("/a4/submit", "reviewer", **slot, answer="측정 완료.")
        assert submitted.status_code == 200, submitted.text
        state = submitted.json()
    # This snapshot represents a previously extracted RFQ with a candidate waiting for its owner.
    def seed(snapshot):
        req = snapshot["requirements"][0]
        citation = req["citations"][0]
        source = next(s for s in snapshot["sources"] if s["chunk_id"] == citation["chunk_id"])
        if scenario in {"covered", "different-clause", "mail-as-reference"}:
            quote = citation["quote"]
            req["text"] = quote
            if scenario == "different-clause":
                quote = "Include the time of inspection."
                source["text"] += "\n" + quote
                # A broad citation may contain an instruction missing from the requirement text.
                citation["quote"] += "\n" + quote
        else:
            quote = "참고치 12 mm"
            source = {"chunk_id": "drawing-1", "filename": "도면.svg", "text": quote, "is_drawing": True}
            if scenario == "explicit-drawing-request":
                quote = source["text"] = "H02 측정 결과를 회신해 주세요."
            if scenario == "partial-quote":
                source["text"] += " 가 맞는지 회신해 주세요."
            if scenario == "linked-dimension":
                req["drawing_review_references"] = [{"chunk_id": source["chunk_id"], "quote": quote}]
            if scenario == "coordinate-row":
                quote = source["text"] = "특성: K7 · x mm: 4±0.2 · y mm: 8±0.2 · 치수: Ø3.5"
            snapshot["sources"].append(source)
        warning = {"reason": "a2_pending_review", "status": "pending_review", "text": quote,
                   "chunk_id": source["chunk_id"], "filename": source["filename"],
                   "proposed_citation": {"quote": quote}}
        if scenario == "invalid-request":
            warning["review_request"] = {"source_id": "S2", "quote": [12]}
            warning["proposed_citation"]["source_id"] = "S2"
        if scenario == "unknown-source":
            warning["chunk_id"] = "missing"
        snapshot["warnings"] = [warning]
        if scenario == "another-candidate":
            snapshot["warnings"].append({**warning, "text": "별도의 미해결 조건"})
        if scenario == "unreadable-file":
            snapshot["warnings"].append({"reason": "no_text_layer", "document_id": "scan"})

    store = api.WorkflowStore(settings.storage_root)
    state = store.mutate(state["intake_id"], state["revision"], "fixture", "owner", {}, lambda _: None, seed, [])
    state = post("/a5").json()
    assert state["report"]["status"] == "interim"
    body = {"warning_index": 0, "decision": "drawing_reference", "rationale": "담당자가 현재 도면 원문을 대조함"}
    if scenario in {"covered", "different-clause"}:
        body.update(decision="covered", requirement_id="R001")
    assert post("/a2/review", "reviewer", **body).status_code == 403
    revision = state["revision"]
    old_trace = state["trace"]
    response = post("/a2/review", **body)
    rejected = scenario in {"different-clause", "unknown-source", "mail-as-reference", "partial-quote",
                            "invalid-request", "linked-dimension", "explicit-drawing-request"}
    assert response.status_code == (422 if rejected else 200), response.text
    if rejected:
        assert client.get(url, headers=token("owner")).json() == state
        assert post("/a5/decision", decision="approve_final").status_code in {409, 422}
    else:
        state = response.json()
        assert state["report"] is None and state["previous_reports"][-1]["status"] == "interim"
        assert state["trace"] == old_trace
        review, = state["a2_reviews"]
        assert review["actor"] == "owner" and review["decision"] == body["decision"]
        assert review["warning"]["status"] == "pending_review" and review["citation"]["quote"]
        assert "a2_reviews" not in client.get(url, headers=token("reviewer")).json()
        replay = client.post(url + "/a2/review", headers=token("owner"), json={"expected_revision": revision, **body})
        assert replay.json() == state
        assert post("/a5/decision", decision="approve_final").status_code == 409
        state = post("/a5").json()
        assert state["report"]["status"] == expected
        if expected == "ready_for_review":
            assert post("/a5/decision", decision="approve_final").status_code == 200
        else:
            assert post("/a5/decision", decision="approve_final").status_code in {409, 422}


def test_reference_requirement_cannot_close_an_obligation_warning():
    source = {"chunk_id": "S", "text": "검사 계획서를 제출하십시오."}
    cite = {"chunk_id": "S", "quote": source["text"]}
    row = {"kind": "source_condition", "requirement_id": "R1", "text": cite["quote"], "citations": [cite]}
    warning = {"reason": "a2_pending_review", "text": cite["quote"], "chunk_id": "S", "proposed_citation": cite}
    assert api.review.review_options(warning, {"S": source}, [row])["covered_by"] == []
