"""초안 · 점검 결과(contracts/drafts.py · checks.py)의 형식 검사."""

import pytest
from pydantic import ValidationError

from optidocu.contracts.checks import CheckResult, EvidenceCheck, Finding
from optidocu.contracts.drafts import Calculation, Claim, Draft, FunctionReply, OpenItem, Provenance, Question

LLM = dict(method="llm", model="claude-opus-5-5", prompt_id="draft-v1", produced_at="2025-10-13T17:00:00+09:00")


def claim(cid="C01", **over):
    fields = dict(claim_id=cid, judgment="B-MP120 A 반복품 재견적이다.", type="직접사실", evidence_ids=["EV-0001"],
                  uncertainty="해당 인용 범위의 기록에 한정한다.")
    fields.update(over)
    return Claim(**fields)


def draft(**over):
    fields = dict(requirement_id="R01", review_status="확인", text="기존 A/R1 경로를 유지해 검토합니다.",
                  claims=[claim()], generation=Provenance(**LLM))
    fields.update(over)
    return Draft(**fields)


def test_claim_types_follow_rubric_rules():
    calc = Calculation(formula="ceil(2004/.999)", inputs={"need": 2004, "yield": 0.999}, result=2007,
                       rounding_policy="올림", unit="개")
    assert claim(type="계산파생", calculation=calc).calculation.result == 2007
    assert claim(type="판단불가", uncertainty=None, alternative_question="현물 상태를 확인할 수 있는가?").type == "판단불가"
    with pytest.raises(ValidationError, match="계산"):
        claim(type="계산파생")
    with pytest.raises(ValidationError, match="판단불가"):
        claim(type="판단불가", uncertainty=None, alternative_question=None)
    with pytest.raises(ValidationError):
        claim(evidence_ids=[])
    with pytest.raises(ValidationError):
        claim(type="추정")


def test_alternative_question_may_be_a_calculation():
    calc = dict(formula="a+b", inputs=[{"value": 1}], result={"x": 2}, rounding_policy="없음", unit="원")
    assert isinstance(claim(alternative_question=calc).alternative_question, Calculation)


@pytest.mark.parametrize("status,extra", [
    ("확인", {}),
    ("조건부", dict(assumptions=["금형 현물확인이 끝나면"])),
    ("조건부", dict(claims=[claim(type="조건부")])),
    ("미확인", dict(claims=[], open_items=[OpenItem(reason="11월 생산 창 미공개", action="생산계획 회신", owner="A-PLAN",
                                                    due="2025-10-13T17:00:00+09:00", state="미회신")])),
    ("미확인", dict(claims=[], questions=[Question(question_id="Q01", to="A-PLAN", question="11월 창은?")])),
    ("대응 불가", {}),
    ("비적용", {}),
])
def test_review_status_needs_what_the_operating_rule_allows(status, extra):
    assert draft(review_status=status, **extra).review_status == status


@pytest.mark.parametrize("status,extra,msg", [
    ("확인", dict(claims=[]), "주장"),
    ("조건부", {}, "전제"),
    ("미확인", dict(claims=[]), "질의"),
    ("비적용", dict(claims=[]), "주장"),
])
def test_review_status_without_support_rejected(status, extra, msg):
    with pytest.raises(ValidationError, match=msg):
        draft(review_status=status, **extra)


def test_draft_links_inside():
    with pytest.raises(ValidationError, match="겹친"):
        draft(claims=[claim("C01"), claim("C01")])
    with pytest.raises(ValidationError, match="주장"):
        draft(questions=[Question(question_id="Q01", to="A-ENG", question="?", claim_ids=["C09"])])
    with pytest.raises(ValidationError, match="겹친"):
        draft(replies=[FunctionReply(function="A-ENG", reply_status="회신", review_status="조건부"),
                       FunctionReply(function="A-ENG", reply_status="미회신")])


def test_function_reply_status_pairs():
    assert FunctionReply(function="A-BUY", reply_status="부분회신").review_status is None
    assert FunctionReply(function="A-QA", reply_status="회신", review_status="조건부", evidence_ids=["EV-0002"])
    with pytest.raises(ValidationError, match="회신이 없"):
        FunctionReply(function="A-PLAN", reply_status="미회신", review_status="확인")
    with pytest.raises(ValidationError):
        FunctionReply(function="ENG", reply_status="회신")


def test_provenance_rules():
    assert Provenance(method="fixed").model is None
    with pytest.raises(ValidationError, match="모델"):
        Provenance(method="llm")
    with pytest.raises(ValidationError):
        Provenance(method="llm", model="x", produced_at="2025-10-13T08:00:00Z")
    with pytest.raises(ValidationError):
        Provenance(method="gpt")


def test_question_due_is_kst():
    assert Question(question_id="Q1", to="A-ENG", question="?", due="2025-10-02T15:00:00+09:00").due.hour == 15
    with pytest.raises(ValidationError):
        Question(question_id="Q1", to="A-ENG", question="?", due="10/2 15시")


def check(**over):
    fields = dict(requirement_id="R01", draft_status="확인", supported_status="조건부",
                  findings=[Finding(finding_id="F01", kind="근거 없는 확약", message="금형 현물확인 없이 확정으로 썼다",
                                    claim_ids=["C01"], evidence_ids=["EV-0001"])],
                  evidence_checks=[EvidenceCheck(evidence_id="EV-0001", in_packet=True, literal_matches=True, in_effect=True)],
                  checker=Provenance(method="rule", prompt_version="checks-0.1"))
    fields.update(over)
    return CheckResult(**fields)


def test_check_result_passes_and_round_trips():
    c = check()
    assert CheckResult.model_validate_json(c.model_dump_json()) == c


def test_check_result_rules():
    with pytest.raises(ValidationError, match="담당"):
        check(findings=[Finding(finding_id="F01", kind="미회신 담당", message="생산계획 미회신")])
    assert check(findings=[Finding(finding_id="F01", kind="미회신 담당", message="생산계획 미회신", function="A-PLAN")])
    with pytest.raises(ValidationError, match="겹친"):
        check(findings=[Finding(finding_id="F01", kind="미응답", message="x")] * 2)
    with pytest.raises(ValidationError, match="겹친"):
        check(evidence_checks=[EvidenceCheck(evidence_id="EV-0001")] * 2)
    with pytest.raises(ValidationError):
        Finding(finding_id="F01", kind="오류", message="x")


def test_open_item_and_quote_lines():
    item = OpenItem(reason="금형 현물확인 미완", action="착수 전 현물확인")
    assert draft(review_status="미확인", claims=[], open_items=[item], quote_lines=["Q01"]).quote_lines == ["Q01"]
    with pytest.raises(ValidationError):
        OpenItem(reason="")
    with pytest.raises(ValidationError):
        OpenItem(reason="x", due="10/13")
    with pytest.raises(ValidationError):
        draft(quote_lines=[""])
