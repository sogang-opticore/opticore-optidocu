import pytest

from optidocu.a_pipeline.a5 import decide_response, reconcile


def assignment(qid="Q1", reviewers=("품질", "설계")):
    return {"question_id": qid, "requirement_id": "R" + qid, "question": "측정 조건은?",
            "primary_department": reviewers[0], "support_departments": list(reviewers[1:]), "status": "confirmed"}


def reply(dept, text, qid="Q1", answer_status="answered"):
    return {"question_id": qid, "department": dept, "status": "submitted", "submitted_by": "A",
            "answer_status": answer_status, "answer": text}


class Model:
    def __init__(self, relationship="equivalent", conditions=None, omit=False, bad_group=False):
        self.relationship = relationship
        self.conditions = conditions or {}
        self.omit = omit
        self.bad_group = bad_group
        self.calls = []

    def complete(self, stage, prompt, payload, schema):
        self.calls.append(stage)
        if stage == "A5.compose":
            return schema(lines=[{"group_id": g["group_id"], "claim_ids":
                [e["claim_id"] for e in g["claims"]][:None if g["relationship"] == "compatible" else 1]}
                for g in payload["verified_groups"]])
        claims = payload["claims"][:-1] if self.omit else payload["claims"]
        return schema(groups=[{"question_id": "Q1",
            "relationship": self.relationship if len(claims) > 1 else "single", "customer_suitable": True,
            "reason": "비교 근거", "requery": "조건을 확정해 주세요.",
            "claims": [{"claim_id": "bogus" if self.bad_group else c["claim_id"], "polarity": "affirmed",
                        "condition_quote": self.conditions.get(c["claim_id"], "")} for c in claims]}])


def run(model, first, second):
    return reconcile(model, assignments=[assignment()], submissions=[reply("품질", first), reply("설계", second)])


def test_equivalent_unit_and_customer_draft_preserves_submitted_sentence():
    model = Model()
    result = run(model, "검사 간격은 1 mm입니다.", "측정 간격은 1000 μm입니다.")
    assert result["status"] == "ready_for_review"
    assert result["items"][0]["groups"][0]["status"] == "verified"
    assert "검사 간격은 1 mm입니다." in result["customer_draft"]
    assert model.calls == ["A5.compare", "A5.compose"]
    assert decide_response(result, actor="owner", decision="approve_final")["owner_decision"]["actor"] == "owner"


def test_backend_finds_mismatch_despite_model_equivalence_and_omits_both_values():
    result = run(Model(), "필요 기간은 6 영업일입니다.", "필요 기간은 8 영업일입니다.")
    assert result["items"][0]["status"] == "conflict"
    assert "6" not in result["customer_draft"] and "8" not in result["customer_draft"]
    assert result["owner_options"] == ["send_interim", "wait_for_replies"]
    with pytest.raises(ValueError):
        decide_response(result, actor="owner", decision="approve_final")


def test_equivalent_quantities_challenge_semantic_conflict():
    result = run(Model("conflict"), "간격은 1 mm입니다.", "간격은 1000 μm입니다.")
    assert result["items"][0]["status"] == "needs_review"


def test_different_conditions_and_values_preserved():
    model = Model("compatible", conditions={"C1": "시제품", "C2": "양산품"})
    result = run(model, "시제품 간격은 1 mm입니다.", "양산품 간격은 2 mm입니다.")
    assert result["status"] == "ready_for_review"
    assert "시제품" in result["customer_draft"] and "양산품" in result["customer_draft"]


@pytest.mark.parametrize(("model", "first", "second"), [
    (Model(), "최대 2 mm입니다.", "최소 2 mm입니다."),
    (Model(), "측정 기간은 1 영업일입니다.", "측정 기간은 1 일입니다."),
    (Model(), "도면 Rev. B입니다.", "도면 Rev. C입니다."),
    (Model("compatible", conditions={"C1": "양산", "C2": "일반"}), "시제품입니다.", "일반입니다."),
    (Model(omit=True), "간격은 3 mm입니다.", "간격은 4 mm입니다."),
])
def test_ambiguous_or_omitted_evidence_keeps_question_open(model, first, second):
    assert run(model, first, second)["status"] == "interim"


def test_no_submissions_needs_no_model_and_does_not_imply_approval():
    model = Model()
    result = reconcile(model, assignments=[assignment()], submissions=[])
    assert result["items"][0]["missing_departments"] == ["품질", "설계"]
    assert not model.calls and result["status"] == "interim" and result["owner_decision"] is None
    with pytest.raises(ValueError):
        decide_response(result, actor="", decision="send_interim")


def test_uses_only_submitted_answer_and_retains_clarification():
    raw = reply("설계", "조건을 재확인해야 합니다.", answer_status="needs_clarification")
    result = reconcile(Model(), assignments=[assignment(reviewers=("설계",))], submissions=[raw])
    assert result["items"][0]["clarification_departments"] == ["설계"]
    assert "조건을 재확인" not in result["customer_draft"]
    with pytest.raises(ValueError):
        reconcile(Model(), assignments=[assignment()], submissions=[{**raw, "status": "draft"}])


def test_rejects_cross_question_claim_reference():
    with pytest.raises(ValueError):
        run(Model(bad_group=True), "예", "예")
