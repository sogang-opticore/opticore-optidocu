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
        if stage == "A5.conditions":
            return schema(relation="disjoint", facets=[{"claim_id": c["claim_id"], "timing": "none",
                          "anchor_quote": c["condition_quote"]} for c in payload["claims"]],
                          reason="서로 다른 적용 대상", distinguishing_case="첫 대상은 두 번째 대상에 속하지 않습니다.")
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


def test_cross_check_inside_one_question_is_skipped():
    # A real DeepSeek run (D04, 2026-11-25) also listed several departments' answers to one question as
    # cross-question checks; 10 of 14 such checks stopped the whole A5 step with a ValueError.
    class Within:
        def complete(self, stage, prompt, payload, schema):
            if stage == "A5.compose":
                return schema(lines=[{"group_id": g["group_id"], "claim_ids": [g["claims"][0]["claim_id"]]}
                                     for g in payload["verified_groups"]])
            assert stage == "A5.compare"
            refs = [{"claim_id": row["claim_id"], "polarity": "affirmed", "condition_quote": ""}
                    for row in payload["claims"]]
            common = {"reason": "같은 답", "requery": "", "customer_suitable": True}
            return schema(groups=[{**common, "question_id": "Q1", "relationship": "equivalent", "claims": refs}],
                          cross_checks=[{**common, "question_id": "Q1", "relationship": "equivalent",
                                         "claims": refs[::-1], "reason": "두 부서의 답변이 같습니다."}])

    report = reconcile(Within(), assignments=[assignment()],
                       submissions=[reply("품질", "측정은 3점입니다."), reply("설계", "측정은 3점입니다.")])
    assert report["cross_checks"] == []
    assert report["items"][0]["status"] == "verified"


def test_cross_question_conflict_holds_both_normally_publishable_answers():
    class Across:
        def complete(self, stage, prompt, payload, schema):
            assert stage == "A5.compare"
            refs = [{"claim_id": row["claim_id"], "polarity": "affirmed", "condition_quote": ""}
                    for row in payload["claims"]]
            common = {"reason": "소요 기간 비교", "requery": "기준 시간을 확인해 주세요.", "customer_suitable": True}
            return schema(groups=[{**common, "question_id": f"Q{i}", "relationship": "single", "claims": [r]}
                                  for i, r in enumerate(refs, 1)],
                          cross_checks=[{**common, "question_id": "Q1", "relationship": "equivalent", "claims": refs}])

    report = reconcile(Across(), assignments=[assignment("Q1", ("구매",)), assignment("Q2", ("생산",))],
                       submissions=[reply("구매", "시료 준비는 12 h입니다."),
                                    reply("생산", "시료 준비는 18 h입니다.", qid="Q2")])
    assert report["cross_checks"][0]["status"] == "conflict"
    assert [item["status"] for item in report["items"]] == ["conflict", "conflict"]
    assert "12 h" not in report["customer_draft"] and "18 h" not in report["customer_draft"]


def test_synonymous_application_conditions_need_independent_grounded_scope_check():
    class ScopeModel(Model):
        def __init__(self, relation="same", counterexample="", timing=("before", "before"), bad_anchor=False):
            super().__init__(conditions={"C1": "초도 출하 전에", "C2": "첫 출하 전"})
            self.relation = relation
            self.counterexample = counterexample
            self.timing = timing
            self.bad_anchor = bad_anchor

        def complete(self, stage, prompt, payload, schema):
            if stage == "A5.conditions":
                self.calls.append(stage)
                return schema(relation=self.relation, reason="각 회신이 가리키는 기준 사건과 선후관계를 비교함",
                              distinguishing_case=self.counterexample,
                              facets=[{"claim_id": c["claim_id"], "timing": t,
                                       "anchor_quote": "다른 사건" if self.bad_anchor else "출하"}
                                      for c, t in zip(payload["claims"], self.timing, strict=True)])
            return super().complete(stage, prompt, payload, schema)

    answer = "초도 출하 전에 측정할 시편은 7개입니다."
    other = "첫 출하 전 측정 가능한 수량은 7개입니다."
    model = ScopeModel()
    result = run(model, answer, other)
    assert result["status"] == "ready_for_review"
    assert result["items"][0]["groups"][0]["scope_check"]["verified_relation"] == "same"
    assert model.calls == ["A5.compare", "A5.conditions", "A5.compose"]
    for conservative in [ScopeModel("uncertain"), ScopeModel(counterexample="기준 사건이 다를 수 있습니다."),
                         ScopeModel(timing=("before", "after")), ScopeModel(bad_anchor=True)]:
        assert run(conservative, answer, other)["status"] == "interim"
    differing_number = run(ScopeModel(), answer, other.replace("7개", "9개"))
    assert differing_number["items"][0]["status"] == "conflict"
