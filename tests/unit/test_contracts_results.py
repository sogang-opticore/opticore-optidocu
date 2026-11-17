"""패킷 단위 결과(contracts/results.py) — 요구사항 · 근거 · 초안 · 점검 결과를 한 사례 · 한 시점으로 묶고 서로의 연결을 잰다."""

import pytest
from pydantic import ValidationError

from optidocu.contracts.checks import CheckResult, EvidenceCheck, Finding
from optidocu.contracts.common import CONTRACT_VERSION
from optidocu.contracts.documents import DocRef, LineSpan
from optidocu.contracts.drafts import Claim, Draft, Provenance
from optidocu.contracts.evidence import Evidence, SourceSpan
from optidocu.contracts.requirements import Requirement
from optidocu.contracts.results import PacketResult

REQ = DocRef(world_id="SCN-D01", doc_id="REQ-B-2025-9001-REQ-v1", doc_revision="1.0")
ENG = DocRef(world_id="SCN-D01", doc_id="REQ-B-2025-9001-ENG", doc_revision="1.0")
OLD = DocRef(world_id="HIST-A-2025", doc_id="QTE-B-2025-0021", doc_revision="01")
RULE = Provenance(method="rule")


def span(doc, line, literal, path):
    return SourceSpan(doc=doc, path=path, sha256="a" * 64, locator=LineSpan(start=line, end=line), literal=literal)


def requirement(rid, line):
    return Requirement(requirement_id=rid, id_form="numbered", request_id="REQ-B-2025-9001", request_rev="01",
                       text=f"{rid} 요구", source=span(REQ, line, f"| {rid} | 분야 | 요구 |",
                                                     "datasets/automotive-rfq/rfqs/D01/requirements-schedule.md"))


def evidence(eid, rid, doc=ENG, **over):
    fields = dict(evidence_id=eid, requirement_id=rid,
                  source=span(doc, 13, "형상·소재·처리 변경이 없어", "datasets/automotive-rfq/histories/D01/engineering.md"),
                  effective_from="2025-10-02T14:00:00+09:00")
    fields.update(over)
    return Evidence(**fields)


def draft(rid, eid, status="확인"):
    return Draft(requirement_id=rid, review_status=status, text="기존 경로 유지", generation=Provenance(method="fixed"),
                 claims=[Claim(claim_id="C01", judgment="경로 유지", type="직접사실", evidence_ids=[eid])])


def result(**over):
    fields = dict(dataset_version="AUTO-RFQ-2026-11-05-r1", case_key="D01", split="development", packet_id="D01-collection",
                  packet_sha256="b" * 64, world_id="SCN-D01", request_id="REQ-B-2025-9001", request_rev="01",
                  stage="collection", as_of="2025-10-13T17:00:00+09:00",
                  requirements=[requirement("R01", 16), requirement("R02", 17)],
                  evidence=[evidence("EV-1", "R01", in_effect=True), evidence("EV-2", "R02")],
                  drafts=[draft("R01", "EV-1"), draft("R02", "EV-2")],
                  checks=[CheckResult(requirement_id="R01", draft_status="확인", checker=RULE,
                                      evidence_checks=[EvidenceCheck(evidence_id="EV-1", in_packet=True, in_effect=True)])])
    fields.update(over)
    return PacketResult(**fields)


def test_packet_result_passes_and_round_trips():
    r = result()
    assert (r.contract_version, r.contract_type) == (CONTRACT_VERSION, "packet_result")
    assert PacketResult.model_validate_json(r.model_dump_json()) == r
    assert r.draft_for("R01").requirement_id == "R01" and r.draft_for("R09") is None


def test_partial_results_pass():
    # 단계마다 앞에서부터 채운다 — 요구사항만 · 요구사항 + 근거만 있어도 된다.
    assert result(evidence=[], drafts=[], checks=[]).requirements
    assert result(drafts=[], checks=[]).evidence


@pytest.mark.parametrize("over,msg", [
    (dict(case_key="H01"), None),
    (dict(split="evaluation"), "분할"),
    (dict(packet_id="D01-intake"), "packet_id"),
    (dict(world_id="SCN-D02"), "world_id"),
    (dict(requirements=[requirement("R01", 16), requirement("R01", 17)]), "겹친"),
    (dict(evidence=[evidence("EV-1", "R01"), evidence("EV-1", "R02")]), "겹친"),
    (dict(evidence=[evidence("EV-1", "R09"), evidence("EV-2", "R02")]), "없는 요구"),
    (dict(drafts=[draft("R01", "EV-9")]), "없는 근거"),
    (dict(drafts=[draft("R01", "EV-1"), draft("R01", "EV-1")]), "겹친"),
    (dict(drafts=[draft("R03", "EV-1")]), "없는 요구"),
])
def test_bad_links_rejected(over, msg):
    with pytest.raises(ValidationError, match=msg):
        result(**over)


def test_requirement_must_belong_to_this_request():
    other = Requirement(requirement_id="R01", id_form="numbered", request_id="REQ-B-2025-9002", request_rev="01",
                        text="x", source=requirement("R01", 16).source)
    with pytest.raises(ValidationError, match="요청"):
        result(requirements=[other], evidence=[], drafts=[], checks=[])


def test_in_effect_must_agree_with_dates_and_as_of():
    expired = dict(effective_from="2025-01-01T00:00:00+09:00", effective_until="2025-10-01T00:00:00+09:00")
    assert result(evidence=[evidence("EV-1", "R01", doc=OLD, in_effect=False, **expired), evidence("EV-2", "R02")],
                  checks=[]).evidence[0].in_effect is False
    with pytest.raises(ValidationError, match="효력"):
        result(evidence=[evidence("EV-1", "R01", doc=OLD, in_effect=True, **expired), evidence("EV-2", "R02")])
    with pytest.raises(ValidationError, match="효력"):
        result(checks=[CheckResult(requirement_id="R01", draft_status="확인", checker=RULE,
                                   evidence_checks=[EvidenceCheck(evidence_id="EV-2", in_effect=False)])])


def test_check_links():
    with pytest.raises(ValidationError, match="초안의 상태"):
        result(checks=[CheckResult(requirement_id="R01", draft_status="조건부", checker=RULE)])
    with pytest.raises(ValidationError, match="없는 주장"):
        result(checks=[CheckResult(requirement_id="R01", draft_status="확인", checker=RULE,
                                   findings=[Finding(finding_id="F1", kind="모호 응답", message="x", claim_ids=["C09"])])])
    with pytest.raises(ValidationError, match="없는 근거"):
        result(checks=[CheckResult(requirement_id="R01", draft_status="확인", checker=RULE,
                                   evidence_checks=[EvidenceCheck(evidence_id="EV-9")])])
    with pytest.raises(ValidationError, match="겹친"):
        result(checks=[CheckResult(requirement_id="R01", draft_status="확인", checker=RULE)] * 2)


def test_requirement_without_draft_needs_a_no_response_finding():
    no_answer = CheckResult(requirement_id="R02", checker=RULE,
                            findings=[Finding(finding_id="F1", kind="미응답", message="R02 초안 없음")])
    assert result(drafts=[draft("R01", "EV-1")], checks=[no_answer]).checks[0].findings[0].kind == "미응답"
    with pytest.raises(ValidationError, match="미응답"):
        result(drafts=[draft("R01", "EV-1")], checks=[CheckResult(requirement_id="R02", checker=RULE)])
    with pytest.raises(ValidationError, match="초안이 없"):
        result(drafts=[draft("R01", "EV-1")],
               checks=[CheckResult(requirement_id="R02", draft_status="확인", checker=RULE, findings=no_answer.findings)])


def test_version_and_type_are_fixed():
    with pytest.raises(ValidationError):
        result(contract_version="0.1")
    with pytest.raises(ValidationError):
        result(contract_type="chunk_set")


def test_replace_revalidates_each_stage():
    base = result(evidence=[], drafts=[], checks=[])
    filled = base.replace(evidence=[evidence("EV-1", "R01"), evidence("EV-2", "R02")], drafts=[draft("R01", "EV-1")])
    assert [d.requirement_id for d in filled.drafts] == ["R01"] and base.drafts == []
    with pytest.raises(ValidationError, match="없는 근거"):
        base.replace(drafts=[draft("R01", "EV-1")])


# ── 팀원 리뷰(2026-11-16) 1.1.1 ① — 미상 기간 · 바탕 없는 효력 판정
def test_unknown_period_cannot_be_judged_in_effect():
    unknown = dict(effective_from=None, effective_status="unknown")
    assert result(evidence=[evidence("EV-1", "R01", in_effect=False, **unknown), evidence("EV-2", "R02")],
                  checks=[]).evidence[0].in_effect is False
    with pytest.raises(ValidationError, match="효력"):
        result(evidence=[evidence("EV-1", "R01", in_effect=True, **unknown), evidence("EV-2", "R02")], checks=[])


def test_evidence_check_needs_a_basis_on_the_evidence():
    blank = evidence("EV-1", "R01", effective_from=None)
    with pytest.raises(ValidationError, match="바탕"):
        result(evidence=[blank, evidence("EV-2", "R02")])        # 점검(checks)이 EV-1 을 in_effect=True 로 대조한다


# ── 팀원 리뷰(2026-11-16) 1.1.1 ③ — 근거는 결과 안의 요구에 연결된다 · 여러 요구가 함께 쓰면 밝힌다
def test_evidence_must_say_which_requirement_it_is_for():
    with pytest.raises(ValidationError, match="밝히지 않은 근거"):
        result(evidence=[evidence("EV-1", None), evidence("EV-2", "R02")], drafts=[draft("R02", "EV-2")], checks=[])
    # 요구가 아직 없는 중간 결과(검색만 한 결과)는 요구 없이 둘 수 있다
    assert result(requirements=[], evidence=[evidence("EV-1", None)], drafts=[], checks=[]).evidence[0].requirement_id is None


def test_draft_and_check_point_only_at_their_own_or_shared_evidence():
    with pytest.raises(ValidationError, match="다른 요구"):
        result(drafts=[draft("R01", "EV-2"), draft("R02", "EV-2")], checks=[])
    with pytest.raises(ValidationError, match="다른 요구"):
        result(checks=[CheckResult(requirement_id="R01", draft_status="확인", checker=RULE,
                                   findings=[Finding(finding_id="F1", kind="모호 응답", message="x", evidence_ids=["EV-2"])])])
    with pytest.raises(ValidationError, match="다른 요구"):
        result(checks=[CheckResult(requirement_id="R01", draft_status="확인", checker=RULE,
                                   evidence_checks=[EvidenceCheck(evidence_id="EV-2", in_packet=True)])])
    shared = evidence("EV-2", "R02", shared_with=["R01"])                    # 공통 근거 — R01 도 쓴다고 밝혔다
    r = result(evidence=[evidence("EV-1", "R01", in_effect=True), shared], drafts=[draft("R01", "EV-2"), draft("R02", "EV-2")])
    assert r.evidence[1].serves("R01") and r.evidence[1].serves("R02") and not r.evidence[0].serves("R02")


@pytest.mark.parametrize("over,msg", [
    (dict(shared_with=["R09"]), "공유 요구"),
    (dict(shared_with=["R02"]), "주인 요구"),
    (dict(shared_with=["R01", "R01"]), "겹친"),
])
def test_shared_with_rules(over, msg):
    with pytest.raises(ValidationError, match=msg):
        result(evidence=[evidence("EV-1", "R01", in_effect=True), evidence("EV-2", "R02", **over)])


def test_shared_evidence_needs_an_owner():
    with pytest.raises(ValidationError, match="주인 요구"):
        evidence("EV-1", None, shared_with=["R01"])
