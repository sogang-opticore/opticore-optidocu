import pytest

from optidocu.a_pipeline.a5 import reconcile


def req(rid, *, conflicts=(), uses=(), context=False):
    return {"requirement_id": rid, "kind": "source_condition" if context else "requirement",
            "response_required": not context, "text": f"request {rid}", "citations": [{"quote": f"source {rid}"}],
            "source_requirement_ids": list(uses), "conflict_ids": list(conflicts)}


def point(pid, rid, kind="customer", deps=(), depts=("QA",)):
    return {"point_id": pid, "requirement_id": rid, "kind": kind, "text": f"review {pid}", "reason": "owner confirmed",
            "source_requirement_ids": [rid, *deps], "responsible_departments": list(depts)}


def assignment(points):
    return {"question_id": "Q", "requirement_id": points[0]["requirement_id"], "question": "review",
            "status": "confirmed", "review_points": points,
            "primary_department": "QA", "support_departments": ["Sales"]}


def reply(answer, *, targets=None, dept="QA", status="answered"):
    row = {"question_id": "Q", "department": dept, "submitted_by": dept, "status": "submitted",
           "answer_status": status, "answer": answer}
    if targets is not None:
        row["target_point_ids"] = targets
    return row


class Model:
    """Fixed coverage decisions to exercise server validation, routing and release boundaries."""
    def __init__(self, matches):
        self.matches = matches
        self.calls = []

    def complete(self, stage, prompt, payload, schema):
        self.calls.append(stage)
        if stage == "A5.coverage":
            rows = []
            for p in payload["points"]:
                state, quotes = self.matches.get((p["point_id"], payload["department"]), ("unanswered", []))
                rows.append({"point_id": p["point_id"], "status": state, "quotes": quotes, "reason": state})
            return schema(points=rows)
        if stage == "A5.compare":
            groups = []
            for pid in payload["questions"]:
                atoms = [c for c in payload["claims"] if c["question_id"] == pid]
                if atoms:
                    groups.append({"question_id": pid, "relationship": "equivalent" if len(atoms) > 1 else "single",
                                   "customer_suitable": True, "reason": "supported", "requery": "수량을 확인해 주세요.",
                                   "claims": [{"claim_id": c["claim_id"], "polarity": "affirmed", "condition_quote": ""}
                                              for c in atoms]})
            return schema(groups=groups)
        assert stage == "A5.compose"
        return schema(lines=[{"group_id": g["group_id"], "claim_ids": [g["claims"][0]["claim_id"]]}
                             for g in payload["verified_groups"]])


PACK = "상자당 17개를 포장합니다."
CERT = "성적서는 제공 가능합니다."


def run(points, reqs, replies, matches):
    return reconcile(Model(matches), assignments=[assignment(points)], submissions=replies, requirements=reqs)


def statuses(report):
    return {r["requirement_id"]: r["status"] for r in report["customer_items"]}


@pytest.mark.parametrize("difference", ["conflict", "uncertain", "polarity", "condition", "claims", "visibility"])
def test_inconsistent_same_point_checks_hold_only_the_affected_customer_item(difference):
    class Inconsistent(Model):
        def complete(self, stage, prompt, payload, schema):
            result = super().complete(stage, prompt, payload, schema)
            if stage == "A5.compare":
                group = next(g for g in result.groups if g.question_id == "P1")
                other = group.model_copy(deep=True)
                if difference in {"conflict", "uncertain"}:
                    other.relationship = difference
                elif difference == "polarity":
                    other.claims[1].polarity = "denied"
                elif difference == "condition":
                    other.claims[0].condition_quote = "이번 견적"
                elif difference == "claims":
                    other.claims = other.claims[:1]
                else:
                    other.customer_suitable = False
                result.cross_checks = [other]
            return result

    included = "이번 견적에 도금을 포함합니다."
    excluded = "이번 견적에서 도금을 제외합니다."
    points = [point("P1", "plating", depts=["QA", "Sales"]), point("P2", "cert")]
    model = Inconsistent({("P1", "QA"): ("answered", [included]), ("P1", "Sales"): ("answered", [excluded]),
                          ("P2", "QA"): ("answered", [CERT])})
    report = reconcile(model, requirements=[req("plating"), req("cert")], assignments=[assignment(points)],
                       submissions=[reply(included, targets=["P1"]), reply(excluded, targets=["P1"], dept="Sales"),
                                    reply(CERT, targets=["P2"])])
    assert statuses(report) == {"plating": "needs_review", "cert": "verified"}
    assert {t["point_id"] for t in report["requery_targets"]} == {"P1"}
    assert included not in report["customer_draft"] and excluded not in report["customer_draft"]
    assert CERT in report["customer_draft"] and "approve_final" not in report["owner_options"]


def test_omitted_customer_demand_is_targeted_and_only_verified_claim_is_released():
    points = [point("P1", "pack"), point("P2", "cert"), point("P3", "pack", "advisory")]
    report = run(points, [req("pack"), req("cert")], [reply(PACK)], {("P1", "QA"): ("answered", [PACK])})
    assert statuses(report) == {"pack": "verified", "cert": "needs_review"}
    assert report["status"] == "interim" and PACK in report["customer_draft"]
    assert [t["point_id"] for t in report["requery_targets"]] == ["P2"]
    assert report["customer_clarifications"] == [] and "approve_final" not in report["owner_options"]


def test_separate_targeted_submissions_keep_earlier_claim_and_ignore_open_advisory():
    points = [point("P1", "pack"), point("P2", "cert"), point("P3", "pack", "advisory")]
    replies = [reply(PACK, targets=["P1", "P3"]), reply(CERT, targets=["P2"])]
    report = run(points, [req("pack"), req("cert")], replies,
                 {("P1", "QA"): ("answered", [PACK]), ("P2", "QA"): ("answered", [CERT])})
    assert report["status"] == "ready_for_review" and report["requery_targets"] == []
    assert PACK in report["customer_draft"] and CERT in report["customer_draft"]
    with pytest.raises(ValueError):
        run(points, [req("pack"), req("cert")], replies + [reply(PACK, targets=["P1"])], {})


def test_unsubmitted_prerequisite_waits_for_responsible_dept_only_and_blocks_dependent_amount():
    pts = [point("P1", "pack"), point("P2", "pack", "prerequisite", depts=["Sales"]), point("P3", "cert")]
    report = run(pts, [req("pack"), req("cert")], [reply(PACK + " " + CERT)],
                 {("P1", "QA"): ("answered", [PACK]), ("P3", "QA"): ("answered", [CERT])})
    assert statuses(report) == {"pack": "pending", "cert": "verified"}
    assert CERT in report["customer_draft"] and PACK not in report["customer_draft"]
    assert report["requery_targets"] == []


def test_conflicting_originals_preempt_department_consensus_only_for_dependent_commitment():
    pts = [point("P1", "pack"), point("P2", "test", deps=["C","D"], depts=["QA","Sales"])]
    rows = [req("pack"), req("test"), req("C", context=True, conflicts=["D"]), req("D", context=True, conflicts=["C"])]
    test = "13개를 검사합니다."
    report = run(pts, rows, [reply(PACK + " " + test), reply(test, dept="Sales")],
                 {("P1","QA"): ("answered",[PACK]), ("P2","QA"): ("answered",[test]),
                  ("P2","Sales"): ("answered",[test])})
    assert statuses(report) == {"pack": "verified", "test": "source_conflict"}
    assert PACK in report["customer_draft"] and test not in report["customer_draft"]
    assert not report["requery_targets"]
    assert report["customer_clarifications"][0]["citations"] == {"C":[{"quote":"source C"}],"D":[{"quote":"source D"}]}


@pytest.mark.parametrize(("match","status"), [(("answered",["not in original"]),"needs_review"),
                                              (("partial",["제공 가능합니다."]),"needs_review")])
def test_partial_or_fabricated_claim_cannot_complete_delivery_request(match, status):
    report = run([point("P", "deliver")], [req("deliver")], [reply("제공 가능합니다.")], {("P","QA"): match})
    assert statuses(report) == {"deliver": status} and "제공 가능합니다" not in report["customer_draft"]
    assert report["requery_targets"][0]["point_id"] == "P"


@pytest.mark.parametrize("text", ["도면이 Rev. C인 경우에만 공급 가능합니다.", "양산품은불가능합니다."])
def test_shorter_substring_cannot_remove_applicability_or_negation(text):
    quote = "공급 가능합니다." if "Rev" in text else "가능합니다."
    report = run([point("P", "offer")], [req("offer")], [reply(text)], {("P","QA"): ("answered", [quote])})
    assert statuses(report) == {"offer": "needs_review"}
    assert quote not in report["customer_draft"]


def test_legacy_context_only_submission_does_not_block_actual_customer_item():
    q = {"question_id":"Q", "question":"검토", "requirement_id":"pack","status":"confirmed","primary_department":"QA"}
    ctx = {**q, "question_id":"meta", "requirement_id":"C", "question":"품번·개정 식별"}
    report = reconcile(Model({("Q-P01","QA"):("answered",[PACK])}), requirements=[req("pack"),req("C", context=True)],
                       assignments=[q,ctx], submissions=[reply(PACK),{**reply("Rev. C 확인."), "question_id":"meta"}])
    assert report["status"] == "ready_for_review" and len(report["customer_items"]) == 1


def test_same_sentence_shared_with_held_original_does_not_leak():
    mixed = "상자당 17개이고 출하 검사 수량은 13개입니다."
    rows = [req("pack"), req("test", conflicts=["C"]), req("C", context=True, conflicts=["test"])]
    pts = [point("P1", "pack"), point("P2", "test")]
    report = run(pts, rows, [reply(mixed)],
                 {("P1","QA"):("answered", [mixed]), ("P2","QA"):("answered", [mixed])})
    assert statuses(report) == {"pack":"needs_review", "test":"source_conflict"}
    assert "13개" not in report["customer_draft"] and "pack" not in report["customer_draft"]
    assert [t["point_id"] for t in report["requery_targets"]] == ["P1"]


@pytest.mark.parametrize("quote_mode", ["complete", "separate", "process-only"])
def test_d01_final_review_preserves_process_and_exclusions(quote_mode):
    # Development fixture: rfqs/D01/requirements-schedule.md L17 and histories/D01/engineering.md L13.
    request = "FS-OIL-R1 방청유·VCI, 무도금. 기존 외형·홀·슬롯·평탄도·모서리 검사 유지; 새 시험/특수특성 지정 없음"
    process = "형상·소재·처리 변경이 없어 PR-01 2개취→DB-01→방청유/VCI→QA→PK 경로를 견적에 유지합니다."
    exclusions = "절곡·도금·신규금형·외부시험은 이번 요구에 없습니다."
    answer = f"{process} {exclusions}"
    department = "생산기술"
    review = {**point("P1", "R02", depts=[department]), "text": request}
    assigned = {**assignment([review]), "question": request,
                "primary_department": department, "support_departments": []}
    requirement = {**req("R02"), "text": request, "citations": [{"quote": request}]}
    quotes = {"complete": [answer], "separate": [process, exclusions], "process-only": [process]}[quote_mode]
    report = reconcile(Model({("P1", department): ("answered", quotes)}),
                       assignments=[assigned], requirements=[requirement],
                       submissions=[reply(answer, dept=department)])
    if quote_mode == "process-only":
        assert report["status"] == "interim"
        assert [t["department"] for t in report["requery_targets"]] == [department]
        assert "approve_final" not in report["owner_options"]
        return
    assert report["status"] == "ready_for_review"
    assert process in report["customer_draft"]
    assert exclusions in report["customer_draft"]


def test_additional_signed_counts_reach_comparison():
    p = point("P", "r", depts=("QA", "Sales"))
    replies = [reply(CERT + " 로트별 검사 수량은 " + count + "개입니다.", dept=d)
               for d, count in [("QA", "11"), ("Sales", "13")]]
    report = run([p], [req("r")], replies, {("P", d): ("answered", [CERT]) for d in ("QA", "Sales")})
    assert report["status"] == "interim" and report["requery_targets"]
    assert "11개" not in report["customer_draft"]


@pytest.mark.parametrize(("second", "conflict"), [("시제품 18개를 납품합니다.", True),
                                                ("양산품 18개를 납품합니다.", False),
                                                ("시제품 최대 18개를 납품합니다.", False)])
def test_partial_quantity_is_compared_only_under_matching_terms(second, conflict):
    first = "시제품 12개를 납품합니다."
    points = [point("P", "qty", depts=["QA", "Sales"])]
    replies = [reply(first, targets=["P"]), reply(second, dept="Sales", targets=["P"])]
    report = run(points, [req("qty")], replies, {("P", "QA"): ("answered", [first]),
                                                 ("P", "Sales"): ("partial", [])})
    review = report["review_points"][0]
    assert (review["status"] == "conflict") == conflict
    if conflict:
        group, = [g for g in review["groups"] if g["status"] == "conflict"]
        assert {c["text"] for c in group["claims"]} == {first, second}
        assert review["requery"].count(group["requery"]) == 1
        assert {r["department"] for r in report["requery_targets"]} == {"QA", "Sales"}


@pytest.mark.parametrize(("second", "conflict"), [
    ("A로트 2차분 공급 수량은 950개입니다.", True),
    ("A로트 2차분\n950개를 공급하겠습니다.", True),
    ("B로트 2차분 공급 수량은 950개입니다.", False),
    ("A로트 2차분 출하 수량은 950개입니다.", False),
    ("A로트 2차분 공급 수량은 1,010개입니다.", False),
    ("A로트 2차분 공급 수량은 950개입니다. 승인 후에만 적용합니다.", False),
    ("A로트 2차분 공급 수량은\n950개입니다.", False),
])
def test_scoped_count_declarations_route_partial_replies(second, conflict):
    first = "A로트 2차분 1010개를 공급하겠습니다."
    points = [point("P", "qty", depts=["QA", "Sales"])]
    replies = [reply(first, targets=["P"]), reply(second, dept="Sales", targets=["P"])]
    report = run(points, [req("qty")], replies, {("P", "QA"): ("answered", [first]),
                                                 ("P", "Sales"): ("partial", [])})
    item, = report["customer_items"]
    assert item["status"] == ("conflict" if conflict else "needs_review")
    assert item["released_claims"] == []
    assert {r["department"] for r in report["requery_targets"]} == ({"QA", "Sales"} if conflict else {"Sales"})
