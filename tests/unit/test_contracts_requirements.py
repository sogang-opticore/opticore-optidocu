"""요구사항 · 근거(contracts/requirements.py · evidence.py)의 형식 검사."""

import pytest
from pydantic import ValidationError

from optidocu.contracts.documents import DocRef, LineSpan
from optidocu.contracts.evidence import Evidence, SourceSpan
from optidocu.contracts.requirements import Requirement

REQ_DOC = DocRef(world_id="SCN-D01", doc_id="REQ-B-2025-9001-REQ-v1", doc_revision="1.0")
ROW = "| R01 | 형상·소재 | DWG-B-MP120/A 유지; MS-CQ10-R1, SPCCT/S, 1.00±0.05mm; 도면 기재 규격/조질·구매형태 확인 |"


def span(start=16, end=None, literal=ROW, **over):
    fields = dict(doc=REQ_DOC, path="datasets/automotive-rfq/rfqs/D01/requirements-schedule.md", sha256="a" * 64,
                  locator=LineSpan(start=start, end=end or start), literal=literal)
    fields.update(over)
    return SourceSpan(**fields)


def requirement(**over):
    fields = dict(requirement_id="R01", id_form="numbered", request_id="REQ-B-2025-9001", request_rev="01",
                  text="형상·소재 — DWG-B-MP120/A 유지", source=span())
    fields.update(over)
    return Requirement(**fields)


def test_numbered_requirement_passes():
    r = requirement(category="형상·소재", owner_function="A-ENG", support_functions=["A-QA", "A-BUY"],
                    importance="필수", request_lines=["L01"], application_stage="견적",
                    answer_due="2025-10-15T17:00:00+09:00")
    assert r.key == "REQ-B-2025-9001/01#R01"


@pytest.mark.parametrize("rid,form,literal,start", [
    ("R01", "numbered", "R01: B-EM310 P0, KS D 3512:2024 / SPCCT / 표준조질 S", 11),
    ("ALT-DQ", "row_label", "| ALT-DQ | 3000개/생산1로트 | 정규소재 비교 | 11/21 B-RECV |", 14),
    ("품번/도면", "row_label", "| 품번/도면 | DWG-B-EM110/B | DWG-B-MP120/A |", 14),
    ("REQ-P10", "paragraph_line", "구매목적은 유지보수 예비품의 보충입니다.", 10),
    ("REQ-10", "paragraph_line", "커넥터위치변경대응 C-HB110 C의2,800개/생산1로트 재견적을요청합니다.", 10),
])
def test_three_id_forms_pass_with_their_source(rid, form, literal, start):
    assert requirement(requirement_id=rid, id_form=form, source=span(start=start, literal=literal)).id_form == form


def test_id_form_must_match_the_id():
    with pytest.raises(ValidationError, match="꼴"):
        requirement(id_form="row_label")
    with pytest.raises(ValidationError, match="꼴"):
        requirement(requirement_id="REQ-P10", id_form="numbered", source=span(start=10, literal="문단"))


def test_paragraph_id_number_is_its_line():
    with pytest.raises(ValidationError, match="줄 번호"):
        requirement(requirement_id="REQ-P10", id_form="paragraph_line", source=span(start=11, literal="문단"))
    with pytest.raises(ValidationError, match="표 행"):
        requirement(requirement_id="REQ-P16", id_form="paragraph_line", source=span(start=16))


def test_labelled_id_must_head_its_source():
    with pytest.raises(ValidationError, match="머리"):
        requirement(source=span(literal="| R02 | 표면·검사 | FS-OIL-R1 방청유·VCI |"))
    with pytest.raises(ValidationError, match="머리"):
        requirement(requirement_id="ALT-CQ", id_form="row_label",
                    source=span(literal="| ALT-DQ | 3000개/생산1로트 | 정규소재 비교 | 11/21 B-RECV |"))


@pytest.mark.parametrize("bad", [
    dict(requirement_id=" R01"), dict(requirement_id=""), dict(text=""), dict(request_lines=["01"]),
    dict(owner_function="ENG"), dict(importance="중요"), dict(missing_info=[""]), dict(unknown="x"),
    dict(answer_due="2025-10-15"), dict(owner_function="A-ENG", support_functions=["A-ENG"]),
])
def test_bad_requirement_fields_rejected(bad):
    with pytest.raises(ValidationError):
        requirement(**bad)


def test_source_span_checks_chunks_and_literal():
    ok = span(start=16, end=18, chunk_ids=["SCN-D01/REQ-B-2025-9001-REQ-v1/1.0#L16", "SCN-D01/REQ-B-2025-9001-REQ-v1/1.0#L17"])
    assert ok.chunk_ids[0].endswith("#L16")
    with pytest.raises(ValidationError, match="다른 문서"):
        span(chunk_ids=["SCN-D01/REQ-B-2025-9001-RFQ-v1/1.0#L16"])
    with pytest.raises(ValidationError, match="겹치지"):
        span(chunk_ids=["SCN-D01/REQ-B-2025-9001-REQ-v1/1.0#L30"])
    with pytest.raises(ValidationError):
        span(literal="")
    with pytest.raises(ValidationError):
        span(path="evaluation/D01/x.json")


def evidence(**over):
    fields = dict(evidence_id="EV-0001", requirement_id="R01", source=span(), score=0.82, rank=1, method="keyword",
                  reason="요구번호 표의 같은 행", effective_from="2025-10-01T08:50:00+09:00", target="PRG-B-E1 / B-MP120 A")
    fields.update(over)
    return Evidence(**fields)


def test_evidence_passes_and_round_trips():
    e = evidence(in_effect=True)
    assert Evidence.model_validate_json(e.model_dump_json()) == e


@pytest.mark.parametrize("bad", [
    dict(evidence_id="근거 1"), dict(rank=0), dict(score=float("nan")), dict(score=float("inf")),
    dict(effective_from="2025-10-01T09:00:00"),
    dict(effective_from="2025-12-31T00:00:00+09:00", effective_until="2025-01-01T00:00:00+09:00"),
])
def test_bad_evidence_rejected(bad):
    with pytest.raises(ValidationError):
        evidence(**bad)


# ── 팀원 리뷰(2026-11-16) 1.1.1 ① — 효력 판정에는 바탕(날짜나 기간의 뜻)이 있어야 한다
def test_in_effect_needs_a_stated_basis():
    """리뷰 재현의 모델 층 — 기간을 비운 채 「효력 있음」만 주면 그 전에는 지나갔다."""
    with pytest.raises(ValidationError, match="바탕"):
        evidence(effective_from=None, target=None, in_effect=True)
    assert evidence(effective_from=None, effective_status="unbounded", in_effect=True).in_effect is True
    assert evidence(effective_from=None, effective_status="unknown", in_effect=False).effective_status == "unknown"
    assert evidence(effective_from=None, in_effect=None).in_effect is None          # 판정하지 않았으면 바탕도 필요 없다
    with pytest.raises(ValidationError, match="날짜가 있으면"):
        evidence(effective_status="unbounded")                                       # 날짜가 있는데 「제한 없음」
