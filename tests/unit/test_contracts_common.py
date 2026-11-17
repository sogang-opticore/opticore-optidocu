"""공통 구조의 공용 칸(contracts/common.py) — 판 번호 · 어휘 · 시각 · 식별자 꼴."""

import typing

import pytest
from pydantic import BaseModel, ValidationError

from optidocu.contracts import common, documents
from optidocu.contracts.common import (
    CONTRACT_VERSION,
    ClaimType,
    FindingKind,
    FunctionRole,
    Importance,
    KstDatetime,
    ReplyStatus,
    RequirementIdForm,
    ReviewStatus,
    Split,
    Stage,
    check_effect_status,
    effect_status,
    in_effect,
    requirement_id_form,
)


def values(alias):
    return list(typing.get_args(alias))


def test_contract_version_is_0_2_and_documents_reexports_it():
    assert CONTRACT_VERSION == "0.2"
    assert documents.CONTRACT_VERSION == CONTRACT_VERSION


def test_vocabularies_keep_data_notation():
    # 데이터 · 팀 문서의 표기 그대로 — 바꾸면 README 「칸의 근거」 표와 함께 고친다.
    assert values(Stage) == ["intake", "collection", "pre_submission"]
    assert values(Split) == ["development", "evaluation"]
    assert values(ReviewStatus) == ["확인", "조건부", "미확인", "대응 불가", "비적용"]
    assert values(ReplyStatus) == ["회신", "부분회신", "미회신", "미요청"]
    assert values(ClaimType) == ["직접사실", "계산파생", "조건부", "판단불가"]
    assert values(Importance) == ["필수", "선택"]
    assert values(FunctionRole) == ["A-SALES", "A-ENG", "A-QA", "A-BUY", "A-PLAN", "A-MGR"]
    assert values(RequirementIdForm) == ["numbered", "row_label", "paragraph_line"]
    assert "미응답" in values(FindingKind) and "근거 없는 확약" in values(FindingKind)
    assert len(values(FindingKind)) == len(set(values(FindingKind))) == 14


def test_documents_vocabularies_come_from_common():
    for name in ("Stage", "ChunkKind", "HeaderForm", "Media", "FailureReason", "SkipReason"):
        assert getattr(documents, name) is getattr(common, name)


class _When(BaseModel):
    at: KstDatetime


@pytest.mark.parametrize("stamp", ["2025-10-01T09:00:00", "2025-10-01T00:00:00+00:00", "2025-10-01T09:00:00Z"])
def test_kst_datetime_rejects_other_offsets(stamp):
    with pytest.raises(ValidationError):
        _When(at=stamp)


def test_kst_datetime_json_schema_has_kst_pattern():
    schema = _When.model_json_schema()["properties"]["at"]
    assert schema["format"] == "date-time" and schema["pattern"] == r"\+09:00$"


@pytest.mark.parametrize("rid,form", [
    ("R01", "numbered"), ("R07", "numbered"),
    ("REQ-P10", "paragraph_line"), ("REQ-10", "paragraph_line"),
    ("ALT-DQ", "row_label"), ("품번/도면", "row_label"), ("R1", "row_label"),
])
def test_requirement_id_form_follows_measured_shapes(rid, form):
    assert requirement_id_form(rid) == form


def test_in_effect_treats_end_as_exclusive():
    _ = _When(at="2025-10-01T09:00:00+09:00").at
    start, end = _When(at="2025-04-08T00:00:00+09:00").at, _When(at="2025-05-10T00:00:00+09:00").at
    assert in_effect(start, start, end) is True
    assert in_effect(end, start, end) is False
    assert in_effect(_, None, None) is True
    assert in_effect(_, start, end) is False
    assert in_effect(start, _, None) is False


# ── 팀원 리뷰(2026-11-16) 1.1.1 ① — 효력 날짜 「미상」과 「기간 제한 없음」을 가른다
def test_unknown_period_is_not_in_effect_but_unbounded_is():
    now = _When(at="2025-10-13T17:00:00+09:00").at
    assert in_effect(now, None, None) is True                       # 날짜 없음 · 뜻 없음 = 기간 제한 없음(패킷 null)
    assert in_effect(now, None, None, "unbounded") is True
    assert in_effect(now, None, None, "unknown") is False             # 미상은 「효력 있음」이 아니다(확인 필요)
    assert (effect_status(None, None), effect_status(now, None), effect_status(None, None, "unknown")) == (
        "unbounded", "stated", "unknown")


@pytest.mark.parametrize("dates,status,msg", [
    ((None, None), "stated", "날짜가 없다"),
    (("2025-01-01T00:00:00+09:00", None), "unknown", "날짜가 있으면"),
    (("2025-01-01T00:00:00+09:00", None), "unbounded", "날짜가 있으면"),
    (("2025-04-01T00:00:00+09:00", "2025-01-01T00:00:00+09:00"), None, "이르다"),
])
def test_effect_fields_must_agree(dates, status, msg):
    f, u = (None if d is None else _When(at=d).at for d in dates)
    with pytest.raises(ValueError, match=msg):
        check_effect_status(f, u, status)
