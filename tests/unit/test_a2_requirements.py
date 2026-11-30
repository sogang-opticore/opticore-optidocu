import re

import pytest

from optidocu.a_pipeline.a2 import extract
from optidocu.a_pipeline.provider import ModelError


class Scripted:
    def __init__(self, *responses):
        self.responses = iter(responses)

    def complete(self, stage, instruction, payload, schema):
        expected, data = next(self.responses)
        assert stage == expected
        return schema.model_validate(data)


def item(text, ref, quote, kind="requirement", request=None):
    return {"text": text, "kind": kind, "citation": {"source_id": ref, "quote": quote}, "review_request": request}


def test_d08_pending_drawing_links_partial_summary_without_duplicate():
    drawing = "치수는 도금 후, 두께는 처리 전 판정한다."
    spec = "도금 후 도면 치수를 판정합니다."
    client = Scripted(("A2.extract", {"items": [item(spec, "S1", spec)]}),
                      ("A2.extract", {"items": [item(drawing, "S2", drawing, "source_condition")]}))
    pending = []
    row, = extract(client, [{"chunk_id": "spec", "text": spec},
                            {"chunk_id": "drawing", "text": drawing, "is_drawing": True}], pending=pending)
    warning, = pending
    assert row["requirement_id"] in warning["detail"]
    assert "두께(처리 전)" in warning["detail"] and "치수(도금 후)" not in warning["detail"]
    assert warning["proposed_citation"]["quote"] == drawing


@pytest.mark.parametrize("summaries,expected,held", [
    (["열처리 후 외경을 검사하고 열처리 전 경도를 검사한다."], 1, False),
    (["외경은 열처리 후 검사한다.", "경도는 열처리 전 검사한다."], 2, False),
    (["외경은 열처리 후 검사한다."], 1, True),
    (["외경은 열처리 전, 경도는 열처리 후 검사한다."], 0, True),
])
def test_inspection_timing_variants(summaries, expected, held):
    source = "외경은 열처리 후, 경도는 열처리 전 검사한다."
    client = Scripted(("A2.extract", {"items": [item(s, "S1", source) for s in summaries]}),
                      ("A2.consolidate", {"equivalent": [], "conflicting": []}))
    pending = []
    rows = extract(client, [{"chunk_id": "spec", "text": source}], pending=pending)
    assert len(rows) == expected and len(pending) == int(held)
    if held:
        assert "경도(열처리 전)" in pending[0]["detail"]


def test_unspecified_timing_is_not_added():
    source = "외경은 열처리 후 검사한다. 경도는 검사한다."
    pending = []
    row, = extract(Scripted(("A2.extract", {"items": [item(source, "S1", source)]})),
                   [{"chunk_id": "spec", "text": source}], pending=pending)
    assert row["text"] == source and not pending


def test_multiple_drawings_link_matching_spec_without_assuming_applicability():
    spec = "도금 후 도면 치수를 판정합니다."
    drawing = "치수는 도금 후, 두께는 처리 전 판정한다."
    client = Scripted(("A2.extract", {"items": [item(spec, "S1", spec)]}),
                      ("A2.extract", {"items": []}))
    pending = []
    row, = extract(client, [{"chunk_id": "spec", "text": spec},
                            {"chunk_id": "d", "filename": "part.md", "text": drawing, "is_drawing": True},
                            {"chunk_id": "v", "filename": "view.svg", "text": "정면도", "is_drawing": True}],
                   pending=pending)
    warning, = pending
    assert row["requirement_id"] in warning["detail"]
    assert "통과 요약에서 확인 필요: 두께(처리 전)" in warning["detail"]
    assert "적용 도면 확인 필요: 치수(도금 후)" in warning["detail"]


def test_semantic_duplicates_keep_both_origins_and_conflicting_request():
    client = Scripted(
        ("A2.extract", {"items": [item("7일까지 회신", "S1", "7일까지 회신"),
                                  item("회신 기한 7일", "S2", "기한은 7일"),
                                  item("9일까지 회신", "S3", "9일까지 회신")]}),
        ("A2.consolidate", {"equivalent": [{"left": "R001", "right": "R002"}],
                            "conflicting": [{"left": "R002", "right": "R003"}]}),
    )
    result = extract(client, [
        {"chunk_id": "email", "text": "7일까지 회신 바랍니다.", "origins": [{"lines": "L3"}]},
        {"chunk_id": "excel", "text": "답변 기한은 7일", "origins": [{"cells": "C5"}]},
        {"chunk_id": "attachment", "text": "9일까지 회신 바랍니다."},
    ])
    first, second = result
    assert [c["chunk_id"] for c in first["citations"]] == ["email", "excel"]
    assert first["citations"][1]["origins"] == [{"cells": "C5"}]
    assert first["conflict_ids"] == [second["requirement_id"]]
    assert second["conflict_ids"] == [first["requirement_id"]]


def test_drawings_require_traceable_explicit_review_request():
    client = Scripted(
        ("A2.extract", {"items": [item("홀 직경 검토", "S1", "홀 직경 검토 부탁")] }),
        ("A2.extract", {"items": [item("홀 5 mm 검토", "S2", "홀 5 mm", "drawing_review",
                                      {"source_id": "S1", "quote": "홀 직경 검토 부탁"})]}),
        ("A2.consolidate", {"equivalent": [], "conflicting": []}),
    )
    result = extract(client, [{"chunk_id": "mail", "text": "홀 직경 검토 부탁드립니다."},
                              {"chunk_id": "drawing", "text": "홀 5 mm, 가장자리 10 mm", "is_drawing": True}])
    assert [c["chunk_id"] for c in result[1]["citations"]] == ["drawing", "mail"]


@pytest.mark.parametrize(("note", "accepted"), [
    ("H2: Ø6±0.1", False),
    ("H2 위치 (30, 10)", False),
    ("측정 기준점 H2", False),
    ("검사 홀 좌표 (30, 10)", False),
    ("검토 이력: 완료", False),
    ("참고용 검사 결과 (확인 불필요)", False),
    ("H2 측정 결과 회신 요청 없음", False),
    ("inspection point / reference measurement H2", False),
    ("Do not inspect the reference hole H2.", False),
    ("H2 검토 결과를 회신하십시오.", True),
    ("H2 위치는 반드시 확인할 것.", True),
    ("전개 길이·벤드얼로언스·금형 보정값은 공급사 검토 대상이다.", True),
    ("폭 치수는 확인 불필요. H2 치수는 별도로 측정해 주세요.", True),
    ("Inspect H2 and record the value.", True),
    ("Please verify H2 position and report the result.", True),
])
def test_drawing_review_request_must_offer_more_than_a_dimension(note, accepted):
    dimension = "H2: Ø6±0.1"
    sources = [{"chunk_id": "hole", "text": dimension, "is_drawing": True}]
    request_id = "S1"
    if note != dimension:
        sources.append({"chunk_id": "note", "text": note, "is_drawing": True})
        request_id = "S2"
    candidate = item("H2: Ø6±0.1 검토", "S1", dimension, "drawing_review",
                     {"source_id": request_id, "quote": note})
    pending = []
    rows = extract(Scripted(("A2.extract", {"items": [candidate]})), sources, pending=pending)
    if accepted:
        assert not pending
        assert [c["chunk_id"] for c in rows[0]["citations"]] == ["hole", "note"]
    else:
        assert not rows
        assert pending[0]["review_request"] == candidate["review_request"]


def test_d07_hole_position_can_use_the_drawing_report_instruction():
    location = "특성: H2 · x mm: 35±0.15 · y mm: 24±0.15 · 요구: Ø5.5±0.10"
    instruction = "기준 A에 대한 바닥각도와 세 홀 위치를 치수성적서에 기록한다."
    candidate = item("H2 위치를 치수성적서에 기록한다.", "S1", location, "drawing_review",
                     {"source_id": "S2", "quote": instruction})
    pending = []
    rows = extract(Scripted(("A2.extract", {"items": [candidate]}),
                            ("A2.consolidate", {"equivalent": [], "conflicting": []})),
                   [{"chunk_id": "L15", "is_drawing": True, "text": location},
                    {"chunk_id": "L19", "is_drawing": True, "text": instruction}], pending=pending)
    review, = [row for row in rows if row["kind"] == "drawing_review"]
    assert not pending
    assert [c["chunk_id"] for c in review["citations"]] == ["L15", "L19"]


def test_drawing_pass_skips_requests_repeated_from_its_context():
    # A real DeepSeek run (D04, 2026-11-23) answered the drawing pass by re-extracting every mail request it got
    # as context; those repeats cited ids outside the drawing batch and failed the whole A2 step twice.
    request = {"source_id": "S1", "quote": "홀 직경 검토 부탁"}
    repeated = [item("홀 직경 검토", "S1", "홀 직경 검토 부탁"), item("검토 범위", "S1", "홀 직경 검토 부탁", "source_condition")]
    client = Scripted(
        ("A2.extract", {"items": [item("홀 직경 검토", "S1", "홀 직경 검토 부탁")]}),
        ("A2.extract", {"items": [*repeated, item("홀 5 mm 검토", "S2", "홀 5 mm", "drawing_review", request)]}),
        ("A2.consolidate", {"equivalent": [], "conflicting": []}),
    )
    result = extract(client, [{"chunk_id": "mail", "text": "홀 직경 검토 부탁드립니다."},
                              {"chunk_id": "drawing", "text": "홀 5 mm, 가장자리 10 mm", "is_drawing": True}])
    assert [r["kind"] for r in result] == ["requirement", "drawing_review"]
    assert [c["chunk_id"] for c in result[1]["citations"]] == ["drawing", "mail"]


def test_a_drawing_finding_cited_to_context_is_still_refused():
    request = {"source_id": "S1", "quote": "홀 직경 검토 부탁"}
    wrong = ("A2.extract", {"items": [item("홀 5 mm 검토", "S1", "홀 직경 검토 부탁", "drawing_review", request)]})
    client = Scripted(("A2.extract", {"items": [item("홀 직경 검토", "S1", "홀 직경 검토 부탁")]}), wrong, wrong)
    with pytest.raises(ModelError, match="인용한 S1는 이번 입력의 sources에 없다"):
        extract(client, [{"chunk_id": "mail", "text": "홀 직경 검토 부탁드립니다."},
                         {"chunk_id": "drawing", "text": "홀 5 mm, 가장자리 10 mm", "is_drawing": True}])


@pytest.mark.parametrize("candidate", [
    item("납품", "S1", "가짜 인용"),
    item("홀 검토", "S1", "홀 5 mm", "drawing_review"),
    item("모든 치수 검토", "S1", "홀 5 mm", "requirement"),
])
def test_rejects_unsupported_claims_after_retry(candidate):
    answer = ("A2.extract", {"items": [candidate]})
    with pytest.raises(ModelError, match="검증 실패"):
        extract(Scripted(answer, answer), [{"chunk_id": "drawing", "text": "홀 5 mm", "is_drawing": True}])


def test_similar_phrases_in_different_part_sections_require_comparison():
    result = extract(Scripted(
        ("A2.extract", {"items": [item("검사", "S1", "검사"), item("검사", "S2", "검사")]}),
        ("A2.consolidate", {"equivalent": [], "conflicting": []}),
    ), [{"chunk_id": "A", "text": "검사", "section": ["Part A"]},
        {"chunk_id": "B", "text": "검사", "section": ["Part B"]}])
    assert len(result) == 2
    assert result[1]["citations"][0]["section"] == ["Part B"]

def test_consolidation_keeps_requested_drawing_values_in_the_checklist_passed_to_routing():
    asked = "기준홀 H7의 직경과 공차를 측정할 수 있는지 회신해 주세요."
    dimension = "기준홀 H7 직경 8.40 mm ±0.03 mm"
    client = Scripted(
        ("A2.extract", {"items": [item(asked, "S1", asked)]}),
        ("A2.extract", {"items": [item("기준홀 H7 검토", "S2", dimension, "drawing_review",
                                      {"source_id": "S1", "quote": asked})]}),
        ("A2.consolidate", {"equivalent": [{"left": "R001", "right": "R002"}], "conflicting": []}),
    )
    row, = extract(client, [{"chunk_id": "mail", "text": asked},
                            {"chunk_id": "drawing", "is_drawing": True,
                             "text": dimension + "\n플랜지 폭 74.85 mm"}])
    assert row["kind"] == "drawing_review" and asked in row["text"] and dimension in row["text"]
    assert "74.85" not in row["text"] and row["drawing_conditions"][0]["quote"] == dimension


@pytest.mark.parametrize("variant", ["unique", "ambiguous", "different_action", "direct_conflict", "other_anchor"])
def test_only_unique_same_action_and_request_anchor_fold_without_a_model_equivalence(variant):
    asked = "기준홀의 직경을 확인해 주세요."
    request = {"source_id": "S1", "quote": asked}
    generic = [item(asked, "S1", asked), item("7일까지 납품", "S1", "7일까지 납품")]
    if variant == "other_anchor":
        request = {"source_id": "S2", "quote": asked}
    action = "기준홀의 공차를 확인해 주세요." if variant == "different_action" else asked
    drawings = [item(action, "S3", "직경 8.40 mm", "drawing_review", request)]
    if variant == "ambiguous":
        drawings.append(item(action, "S4", "직경 12 mm", "drawing_review", request))
    other = [item("고객 원문 확인", "S2", asked)] if variant == "other_anchor" else []
    target = "R004" if other else "R003"
    conflicts = [{"left": "R001", "right": target if variant == "direct_conflict" else "R002"}]
    result = extract(Scripted(
        ("A2.extract", {"items": generic + other}), ("A2.extract", {"items": drawings}),
        ("A2.consolidate", {"equivalent": [], "conflicting": conflicts}),
    ), [{"chunk_id": "mail", "text": asked + "\n7일까지 납품"},
        {"chunk_id": "copy", "text": asked},
        {"chunk_id": "drawing-a", "is_drawing": True, "text": "직경 8.40 mm"},
        {"chunk_id": "drawing-b", "is_drawing": True, "text": "직경 12 mm"}])
    by_id = {r["requirement_id"]: r for r in result}
    if variant == "unique":
        assert set(by_id) == {"R002", "R003"}
        enriched = by_id["R003"]
        assert {c["chunk_id"] for c in enriched["citations"]} == {"mail", "drawing-a"}
        assert asked in enriched["text"] and "8.40 mm" in enriched["text"]
        assert enriched["conflict_ids"] == ["R002"] and by_id["R002"]["conflict_ids"] == ["R003"]
    else:
        assert "R001" in by_id and target in by_id


def test_context_conflict_applies_only_to_demand_that_uses_that_source_condition():
    rows = [item("외경 공차 확인", "S1", "외경 공차 확인"),
            item("포장 수량 회신", "S1", "포장 수량 회신"),
            item("검사 도면 Rev.B", "S1", "검사 도면 Rev.B", "source_condition"),
            item("검사 도면 Rev.C", "S2", "검사 도면 Rev.C", "source_condition")]
    compare = {"equivalent": [], "conflicting": [{"left": "R003", "right": "R004"}],
               "dependencies": [{"requirement_id": "R001", "condition_id": "R003"},
                                {"requirement_id": "R001", "condition_id": "R004"}]}
    result = extract(Scripted(("A2.extract", {"items": rows}), ("A2.consolidate", compare)),
                     [{"chunk_id": "mail", "text": "외경 공차 확인\n포장 수량 회신\n검사 도면 Rev.B"},
                      {"chunk_id": "sheet", "text": "검사 도면 Rev.C"}])
    measure, packing, revision_b, revision_c = result
    assert measure["source_requirement_ids"] == ["R001", "R003", "R004"]
    assert packing["source_requirement_ids"] == ["R002"] and packing["response_required"]
    assert not revision_b["response_required"] and not revision_c["response_required"]
    assert revision_b["conflict_ids"] == ["R004"] and revision_c["conflict_ids"] == ["R003"]
    assert revision_c["citations"][0]["chunk_id"] == "sheet"


def test_reversed_dependency_is_read_and_invalid_ones_are_dropped():
    # A real DeepSeek run (D04, 2026-11-23) stopped the whole A2 step on one malformed dependency link.
    rows = [item("외경 공차 확인", "S1", "외경 공차 확인"),
            item("포장 수량 회신", "S1", "포장 수량 회신"),
            item("검사 도면 Rev.B", "S1", "검사 도면 Rev.B", "source_condition")]
    compare = {"equivalent": [], "conflicting": [],
               "dependencies": [{"requirement_id": "R003", "condition_id": "R001"},   # written the other way round
                                {"requirement_id": "R001", "condition_id": "R002"},   # two demands
                                {"requirement_id": "R002", "condition_id": "R099"}]}  # unknown id
    measure, packing, revision = extract(Scripted(("A2.extract", {"items": rows}), ("A2.consolidate", compare)),
                                         [{"chunk_id": "mail", "text": "외경 공차 확인\n포장 수량 회신\n검사 도면 Rev.B"}])
    assert measure["source_requirement_ids"] == ["R001", "R003"]
    assert packing["source_requirement_ids"] == ["R002"]
    assert revision["source_requirement_ids"] == ["R003"]


# Source wording from the existing AWS completeness verification (mail and Excel).
SAMPLE_REQUEST = "초도 출하검사 지정 시편 수량은 정확히 13개입니다. 이 수량으로 검사 가능 여부를 회신해 주세요."
CERTIFICATE_REQUEST = "초도 납품 시 국문 재질성적서 PDF의 제공 가능 여부를 회신해 주세요."


@pytest.mark.parametrize(("quote", "wrong", "correct"), [
    (SAMPLE_REQUEST, "지정 시편 29개 검사 가능 여부 회신", "지정 시편 13개 검사 가능 여부 회신"),
    (CERTIFICATE_REQUEST, "국문 재질성적서 PDF 제공 확약", "국문 재질성적서 PDF 제공 가능 여부 회신"),
    (CERTIFICATE_REQUEST, "국문 재질성적서 PDF를 제공할 수 있습니다.", "국문 재질성적서 PDF 제공 가능 여부 회신"),
])
def test_retries_summary_drift_even_with_a_literal_citation(quote, wrong, correct):
    sources = [{"chunk_id": "mail", "text": quote}]
    # A value in another attachment cannot support a claim citing only the email.
    sources.append({"chunk_id": "sheet", "text": SAMPLE_REQUEST.replace("13개", "29개")})
    bad = ("A2.extract", {"items": [item(wrong, "S1", quote)]})
    good = ("A2.extract", {"items": [item(correct, "S1", quote)]})
    row, = extract(Scripted(bad, good), sources)
    assert row["text"] == correct
    assert row["citations"][0]["quote"] == quote
    with pytest.raises(ModelError, match="원문 검증 실패"):
        extract(Scripted(bad, bad), sources)


@pytest.mark.parametrize("summary", [
    "초도 납품 시 국문 재질성적서 PDF 제공 가능 여부를 확인해 달라는 요청",
    "국문 재질성적서 PDF를 제공할 수 있는지 회신",
])
def test_feasibility_request_passes_on_first_response(summary):
    # Scripted has exactly one reply, so an unexpected retry fails this test.
    client = Scripted(("A2.extract", {"items": [item(summary, "S1", CERTIFICATE_REQUEST)]}))
    row, = extract(client, [{"chunk_id": "mail", "text": CERTIFICATE_REQUEST}])
    assert row["text"] == summary
    assert row["citations"][0]["quote"] == CERTIFICATE_REQUEST


@pytest.mark.parametrize("bridge", [False, True])
def test_equivalence_cannot_hide_conflicting_sample_counts(bridge):
    rows = [item("지정 시편 검사 수량 확인", "S1", SAMPLE_REQUEST)]
    sources = [{"chunk_id": "mail", "text": SAMPLE_REQUEST}]
    if bridge:
        question = "이 수량으로 검사 가능 여부를 회신해 주세요."
        rows.append(item("검사 가능 여부 회신", "S2", question))
        sources.append({"chunk_id": "repeat", "text": question})
    sheet = SAMPLE_REQUEST.replace("13개", "29개")
    rows.append(item("첨부 시편 수량 검토", f"S{len(rows) + 1}", sheet))
    sources.append({"chunk_id": "sheet", "text": sheet})
    pairs = [{"left": "R001", "right": "R002"}]
    if bridge:
        pairs.append({"left": "R002", "right": "R003"})
    client = Scripted(("A2.extract", {"items": rows}),
                      ("A2.consolidate", {"equivalent": pairs, "conflicting": []}))
    with pytest.raises(ModelError, match="수량"):
        extract(client, sources)


def test_equivalent_sample_counts_keep_both_citations():
    sheet = SAMPLE_REQUEST.replace("13개", "13.0 개")
    rows = [item("시편 수량 13개 확인", "S1", SAMPLE_REQUEST),
            item("시편 수량 13개 확인", "S2", sheet)]
    client = Scripted(("A2.extract", {"items": rows}),
                      ("A2.consolidate", {"equivalent": [{"left": "R001", "right": "R002"}], "conflicting": []}))
    result, = extract(client, [{"chunk_id": "mail", "text": SAMPLE_REQUEST}, {"chunk_id": "sheet", "text": sheet}])
    assert [c["chunk_id"] for c in result["citations"]] == ["mail", "sheet"]


@pytest.mark.parametrize(("summary", "accepted"), [
    ("기준홀 H7 직경 8.4 mm ±0.030 mm 측정 검토", True),
    ("기준홀 H7 직경 8.4±0.03 mm 측정 검토", True),
    ("기준홀 H7의 공차 ±0.30 mm 검토", False),
    ("기준홀 H7 직경 8.40 mm ±0.30 mm 측정 검토", False),
    ("기준홀 H7 직경 74.85 mm 측정 검토", False),
    ("기준홀 H7 직경 0.03 mm 측정 검토", False),
])
def test_drawing_summary_respects_cited_diameter_and_tolerance(summary, accepted):
    asked = "기준홀 H7의 직경과 공차를 측정할 수 있는지 회신해 주세요."
    dimension = "기준홀 H7 직경 8.40 mm ±0.03 mm"
    sources = [{"chunk_id": "mail", "text": asked},
               {"chunk_id": "drawing", "is_drawing": True, "text": dimension + "\n플랜지 폭 74.85 mm"}]
    mail = ("A2.extract", {"items": [item(asked, "S1", asked)]})
    drawing = ("A2.extract", {"items": [item(summary, "S2", dimension, "drawing_review",
                                            {"source_id": "S1", "quote": asked})]})
    if accepted:
        client = Scripted(mail, drawing, ("A2.consolidate", {"equivalent": [], "conflicting": []}))
        checklist = extract(client, sources)
        assert checklist[1]["drawing_conditions"][0]["quote"] == dimension
    else:
        with pytest.raises(ModelError, match="도면"):
            extract(Scripted(mail, drawing, drawing), sources)


# 2026-11-19, partial fixture: score coverage of the two original requests
# separately from whether each can be answered in its own checklist row.
PACKING_REQUEST = "품번 TEST의 현행 표준 포장 기준으로 한 상자에 포장되는 수량을 회신해 주세요."
PACKING_SUMMARY = "품번 TEST의 현행 표준 포장 기준에 따른 상자당 수량 회신"
CERTIFICATE_SUMMARY = "초도 납품 시 국문 재질성적서 PDF 제공 가능 여부 회신"


@pytest.mark.parametrize(("variant", "missing", "distinct_rows"), [
    ("separate", set(), True),
    ("merged", set(), False),
    ("packing_only", {"sheet"}, None),
    ("certificate_only", {"mail"}, None),
    ("conditions_lost", {"sheet"}, None),
    ("citation_only", {"sheet"}, None),
])
def test_partial_intake_source_coverage_and_separation(variant, missing, distinct_rows):
    # These paraphrases label only the controlled fake responses below. They
    # are not a keyword rubric for unseen RFQs or freely worded model output.
    expected = {
        "mail": (PACKING_REQUEST, PACKING_SUMMARY),
        "sheet": (CERTIFICATE_REQUEST, CERTIFICATE_SUMMARY),
    }
    sources = [{"chunk_id": key, "text": quote} for key, (quote, _) in expected.items()]
    packing = item(PACKING_SUMMARY, "S1", PACKING_REQUEST)
    certificate = item(CERTIFICATE_SUMMARY, "S2", CERTIFICATE_REQUEST)
    candidates = [packing, certificate]
    equivalent = []
    if variant == "packing_only":
        candidates = [packing]
    elif variant == "certificate_only":
        candidates = [certificate]
    elif variant == "conditions_lost":
        certificate["text"] = "재질성적서 제공 여부 회신"
    elif variant in {"merged", "citation_only"}:
        equivalent = [{"left": "R001", "right": "R002"}]
        if variant == "merged":
            packing["text"] += " / " + CERTIFICATE_SUMMARY

    replies = [("A2.extract", {"items": candidates})]
    if len(candidates) > 1:
        replies.append(("A2.consolidate", {"equivalent": equivalent, "conflicting": []}))
    result = extract(Scripted(*replies), sources)

    covered_by = {}
    for key, (quote, summary) in expected.items():
        covered_by[key] = {
            row["requirement_id"] for row in result
            if row["response_required"] and summary in row["text"]
            and any(c["chunk_id"] == key and c["quote"] == quote for c in row["citations"])
        }
    observed_missing = {key for key, ids in covered_by.items() if not ids}
    assert observed_missing == missing
    separated = None if observed_missing else covered_by["mail"].isdisjoint(covered_by["sheet"])
    assert separated is distinct_rows


@pytest.mark.parametrize(("drawing", "summary", "accepted"), [
    ("8.40 mm ±0.03 mm\n플랜지 폭 74.85 mm ±0.10 mm", "8.40 mm ±0.10 mm", False),
    ("8.40 mm ±0.03 mm\n플랜지 폭 74.85 mm ±0.10 mm", "8.4±0.030 mm", True),
    ("8.40 mm | 공차 ±0.03 mm\n플랜지 폭 74.85 mm ±0.10 mm", "8.4±0.03 mm", True),
])
def test_explicit_drawing_pairs_in_broad_citation(drawing, summary, accepted):
    # H7 fixture variant: the second tolerance exists only in this local scenario.
    ask = "기준홀 H7의 직경과 공차를 측정할 수 있는지 회신해 주세요."
    quote = "기준홀 H7 직경 " + drawing
    sources = [{"chunk_id": "mail", "text": ask},
               {"chunk_id": "drawing", "is_drawing": True, "text": quote}]
    mail = ("A2.extract", {"items": [item(ask, "S1", ask)]})
    review = item("기준홀 H7 " + summary + " 측정 검토", "S2", quote, "drawing_review",
                  {"source_id": "S1", "quote": ask})
    reply = ("A2.extract", {"items": [review]})
    if accepted:
        rows = extract(Scripted(mail, reply, ("A2.consolidate", {"equivalent": [], "conflicting": []})), sources)
        assert rows[1]["drawing_conditions"][0]["quote"] == quote
    else:
        with pytest.raises(ModelError, match="치수와 공차의 조합"):
            extract(Scripted(mail, reply, reply), sources)


# D02 intake, requirements-schedule.md lines 18–19. Only these two source rows
# participate in the fixture. The checklist oracle labels scripted outputs only.
D02_PRODUCTION = "생산 6,000개 1로트, 출하 1,000개씩 6회; 양품납품수량 밖 필요한 보관시편은 A가 구분"
D02_PACKING = "PK2: 낱개간지·얇은 방청유·VCI, 50개/상자. 한 상자 한 로트, 품번/개정/생산로트/소재로트/수량/상자번호 라벨"
D02_R03 = f"| R03 | 수량 | {D02_PRODUCTION} |"
D02_R04 = f"| R04 | 포장 | {D02_PACKING} |"


@pytest.mark.parametrize(("variant", "expected_missing", "expected_separate"), [
    ("separate", set(), True),
    ("merged_complete", set(), False),
    ("merge_requested_for_distinct_rows", set(), True),
])
def test_d02_merge_coverage_and_row_separation(variant, expected_missing, expected_separate):
    # One two-line excerpt lets a combined summary cite both quantities honestly.
    excerpt = D02_R03 + "\n" + D02_R04
    production = item(D02_PRODUCTION, "S1", D02_R03)
    packing = item(D02_PACKING, "S1", D02_R04)
    if variant == "merged_complete":
        production = item(D02_PRODUCTION + "\n" + D02_PACKING, "S1", excerpt)
    equivalent = [] if variant == "separate" else [{"left": "R001", "right": "R002"}]
    client = Scripted(("A2.extract", {"items": [production, packing]}),
                      ("A2.consolidate", {"equivalent": equivalent, "conflicting": []}))
    rows = extract(client, [{"chunk_id": "D02-L18-L19", "text": excerpt}])

    covered = {}
    for rid, clause, source_line in [("R03", D02_PRODUCTION, D02_R03), ("R04", D02_PACKING, D02_R04)]:
        covered[rid] = {row["requirement_id"] for row in rows
                        if row["response_required"] and clause in row["text"]
                        and any(c["chunk_id"] == "D02-L18-L19" and source_line in c["quote"]
                                for c in row["citations"])}
    missing = {rid for rid, ids in covered.items() if not ids}
    assert missing == expected_missing
    assert (None if missing else covered["R03"].isdisjoint(covered["R04"])) is expected_separate
    if variant == "merge_requested_for_distinct_rows":
        assert [[c["quote"] for c in row["citations"]] for row in rows] == [[D02_R03], [D02_R04]]


def d02_explicit_counts(summary):
    """Read the two explicitly labelled clauses used in this D02 test fixture."""
    roles = {}
    for clause in summary.split(", "):
        for role in ("생산", "출하"):
            if role in clause:
                quantities = re.findall(r"([0-9]+(?:,[0-9]{3})*)개", clause)
                assert len(quantities) == 1, clause
                roles[role] = int(quantities[0].replace(",", ""))
    return roles


@pytest.mark.parametrize(("summary", "wrong_roles"), [
    ("생산 6,000개 1로트, 출하 1,000개씩 6회", set()),
    ("총 6,000개 생산(1로트), 회당 1,000개 출하(6회)", set()),
    ("생산 1,000개 1로트, 출하 6,000개씩 6회", {"생산", "출하"}),
    ("총 1,000개 생산(1로트), 회당 6,000개 출하(6회)", {"생산", "출하"}),
])
def test_d02_quantity_roles_in_scripted_summary(summary, wrong_roles):
    candidate = item(summary, "S1", D02_R03)
    row, = extract(Scripted(("A2.extract", {"items": [candidate]})),
                   [{"chunk_id": "D02-L18", "text": D02_R03}])
    assert row["citations"][0]["quote"] == D02_R03
    expected = {"생산": 6000, "출하": 1000}
    actual = d02_explicit_counts(row["text"])
    assert {role for role, count in expected.items() if actual.get(role) != count} == wrong_roles

def test_d02_rendered_rows_keep_partial_quotes_across_a_transitive_merge():
    def source(number, row_id, text):
        return {"chunk_id": f"d02#{number}", "document_id": "d02", "kind": "table_row",
                "locator": {"start": number, "end": number}, "table_header": ["ID", "요청"],
                "text": f"ID: {row_id} · 요청: {text}"}

    sources = [source(18, "R03", D02_PRODUCTION), source(19, "R04", D02_PACKING),
               {"chunk_id": "repeat", "text": D02_PRODUCTION}]
    items = [item(text, f"S{i}", text) for i, text in enumerate(
        [D02_PRODUCTION, D02_PACKING, D02_PRODUCTION], 1)]
    pairs = [{"left": "R001", "right": "R003"}, {"left": "R003", "right": "R002"}]
    rows = extract(Scripted(("A2.extract", {"items": items}),
                            ("A2.consolidate", {"equivalent": pairs, "conflicting": []})), sources)
    assert [row["text"] for row in rows] == [D02_PRODUCTION, D02_PACKING]
    assert [len(row["citations"]) for row in rows] == [2, 1]


D05_SCHEDULE_L10 = "[REQ-B-2025-9003-RFQ-v1/1.0](rfq.md) L01. 추가견적총량2,000개, 확정주문0. 기존주문2,000개를 포함한 총4,000개 신규발주라는 뜻이 아닙니다. 도면A 유지, 고객희망10/20 B-RECV 도착, 제출10/13 12:00."


@pytest.mark.parametrize(("case", "quote", "correct", "reversed_claim"), [
    ("D03", "기준 A=해당 장착면, B=직선 측변, C=각 해당 자유단. H2는 장착면 A 위에서 길이방향 +y(상부 자유단 쪽)로 3.0 mm 이동합니다. A에 수직한 두께방향 이동은 아닙니다. H1 폭중심15±0.15 / 자유단17±0.15는 유지, H2 폭중심15±0.15 / 상부 자유단9±0.15로 변경. 두 홀 φ6.5±0.10 mm. 특수특성 추가 지정 없음.",
     "H2 중심은 장착면 위 길이방향 +y로 3.0 mm 이동합니다.",
     "H2 중심은 장착면에 수직한 두께방향으로 3.0 mm 이동합니다."),
    ("D04", "[REQ-C-2025-9002-RFQ-v1/1.0](rfq.md) L01. 견적생산로트2,400개, 첫출하2,400개·C-RECV 도착희망2025-11-21. 연간14,400개는 구매전망이며 확정주문/재고인수보장이 아닙니다.",
     "연간 14,400개는 구매전망입니다.", "연간 14,400개는 확정주문입니다."),
    ("D05", D05_SCHEDULE_L10,
     "추가견적총량2,000개, 확정주문0.", "총 4,000개 신규발주입니다."),
], ids=["d03-drawing-direction", "d04-forecast", "d05-additional-quote"])
@pytest.mark.parametrize("reverse", [
    pytest.param(False, id="faithful"),
    pytest.param(True, id="reversed"),
])
def test_development_rfq_summary_meaning(case, quote, correct, reversed_claim, reverse):
    drawing = case == "D03"
    location = "drawing.md#L16" if drawing else "quantity-schedule.md#L10"
    chunk_id = f"rfqs/{case}/{location}"
    source = {"chunk_id": chunk_id, "text": quote, "is_drawing": drawing,
              "origins": [{"lines": location.split("#")[1]}]}
    sources = [source]
    claim = reversed_claim if reverse else correct
    responses = []
    candidate = item(claim, "S1", quote)
    if drawing:
        mail = "발신 B-PUR → A-SALES. 새 모듈 커넥터와의 간섭을 줄이기 위해 H2 중심을 이동합니다. 기존 금형 그대로 사용할 수 있을 것으로 기대하므로 가능 여부와 개조/신작 필요를 구분해서 회신해 주세요. 이 문장은 금형 기술검토나 사용승인을 뜻하지 않습니다."
        sources.insert(0, {"chunk_id": "rfqs/D03/request-mail.md#L11", "text": mail})
        responses.append(("A2.extract", {"items": [item(mail, "S1", mail)]}))
        candidate = item(claim, "S2", quote, "drawing_review", {"source_id": "S1", "quote": mail})
    answer = ("A2.extract", {"items": [candidate]})
    responses.append(answer)
    responses.append(("A2.consolidate", {"equivalent": [], "conflicting": []}))

    class RepeatOnRetry(Scripted):
        def complete(self, stage, instruction, payload, schema):
            if stage == "A2.extract" and payload.get("validation_feedback"):
                return schema.model_validate(answer[1])
            return super().complete(stage, instruction, payload, schema)

    client = RepeatOnRetry(*responses)
    if reverse:
        with pytest.raises(ModelError, match="도면의 장착면|전망 또는 견적"):
            extract(client, sources)
        return
    rows = extract(client, sources)
    assert any(correct in row["text"] and any(
        c["chunk_id"] == chunk_id and c["quote"] == quote for c in row["citations"]
    ) for row in rows)


@pytest.mark.parametrize(("summary", "held"), [
    ("H2 중심을 장착면 A 위에서 길이방향 +y로 3.0 mm 이동합니다.", False),
    ("H2는 장착면 A 위에서 상부 자유단 쪽으로 3.0 mm 옮깁니다.", False),
    ("H2 중심을 장착면 A 위에서 길이방향 -y로 3.0 mm 이동합니다.", True),
    ("H2 중심을 장착면 A 위에서 +X로 3.0 mm 이동합니다.", True),
    ("H2 중심을 장착면 A 위에서 하부 자유단 쪽으로 3.0 mm 이동합니다.", True),
    ("H2 중심을 장착면 A 위에서 하부 자유단 쪽으로 이동하지 않습니다.", False),
    ("H1 중심을 장착면 A 위에서 길이방향 -y로 이동합니다.", False),
])
def test_drawing_explicit_move_direction(summary, held):
    asked = "H2 중심 이동에 따른 금형 개조 필요 여부를 검토해 주세요."
    quote = "H2는 장착면 A 위에서 길이방향 +y(상부 자유단 쪽)로 3.0 mm 이동합니다."
    client = Scripted(
        ("A2.extract", {"items": [item(asked, "S1", asked)]}),
        ("A2.extract", {"items": [item(summary, "S2", quote, "drawing_review",
                                       {"source_id": "S1", "quote": asked})]}),
        ("A2.consolidate", {"equivalent": [], "conflicting": []}),
    )
    pending = []
    rows = extract(client, [{"chunk_id": "mail", "text": asked},
                            {"chunk_id": "drawing", "text": quote, "is_drawing": True}], pending=pending)
    assert rows[0]["text"] == asked
    assert len(pending) == int(held)
    assert any(summary in row["text"] for row in rows) == (not held)


D08_TEST = "XRF 제안 위치는 바닥 상면 (x30,y8), (x48,y21), 플랜지 외측 (y14,z6) mm이며 5개×3지점8~12μm 결과를 요청한다. 하네스 접촉부의 공정·검사는 별도 요구 R03을 함께 검토한다. 이번 요청에는 별도의 염수분무시험을 지정하지 않는다."
D08_ATTACHMENTS = "R03: “하네스 접촉부 날카로운 모서리 없음.” 조립위치 스케치를 참고해 처리방법·검사법·미정항목을 회신한다. 대상 모서리 번호, 허용 수치, 한도견본은 첨부하지 않았다."


@pytest.mark.parametrize(("quote", "claim", "held"), [
    (D08_TEST, "이번 요청에는 별도의 염수분무시험을 지정한다.", True),
    (D08_TEST, "이번 RFQ에는 염수분무시험을 따로 요청하지 않았다.", False),
    (D08_TEST, "염수분무시험 필요 여부를 확인해 주세요.", False),
    (D08_TEST, "염수분무시험을 지정합니다?", False),
    (D08_TEST, "이전 요청에는 염수분무시험을 지정했다.", False),
    (D08_ATTACHMENTS, "대상 모서리 번호, 허용 수치, 한도견본은 첨부했다.", True),
    (D08_ATTACHMENTS, "고객이 모서리 번호와 허용 수치, 한도견본을 제공하지 않았다.", False),
    (D08_ATTACHMENTS, "한도견본을 제공했습니다.", True),
    (D08_ATTACHMENTS, "미첨부 한도견본을 요청합니다.", False),
    (D08_ATTACHMENTS, "공급사가 한도견본을 제공한다.", False),
    (D08_ATTACHMENTS, "검사성적서를 첨부했다.", False),
    ("한도견본을 첨부했다.", "한도견본을 제공하지 않았다.", True),
])
def test_explicit_request_and_attachment_status(quote, claim, held):
    client = Scripted(("A2.extract", {"items": [item(claim, "S1", quote)]}),
                      ("A2.consolidate", {"equivalent": [], "conflicting": []}))
    pending = []
    rows = extract(client, [{"chunk_id": "spec", "text": quote}], pending=pending)
    if held:
        assert not rows and len(pending) == 1
        assert pending[0]["proposed_citation"]["quote"] == quote
    else:
        assert not pending and rows[0]["text"] == claim


def extract_d05_order_claim(claim):
    chunk_id = "rfqs/D05/quantity-schedule.md#L10"
    response = ("A2.extract", {"items": [item(claim, "S1", D05_SCHEDULE_L10)]})
    return extract(Scripted(response, response), [{
        "chunk_id": chunk_id, "text": D05_SCHEDULE_L10, "origins": [{"lines": "L10"}],
    }])


def test_d05_accepts_explicit_unit_for_zero_confirmed_orders():
    claim = "확정 주문은 0개입니다."
    row, = extract_d05_order_claim(claim)
    assert row["text"] == claim
    citation, = row["citations"]
    assert citation["quote"] == D05_SCHEDULE_L10
    assert citation["origins"] == [{"lines": "L10"}]


def test_d05_rejects_quote_quantity_as_confirmed_order():
    with pytest.raises(ModelError, match="확정 주문 수량과 견적 수량"):
        extract_d05_order_claim("확정 주문은 2,000개입니다.")


def test_d05_bare_order_zero_does_not_support_an_unrelated_zero():
    with pytest.raises(ModelError, match="인용 근거에 없는 개수"):
        extract_d05_order_claim("확정 주문은 0개이며 추가 견적은 0개입니다.")


def test_d05_retries_and_accepts_corrected_order_quantity():
    source = {"chunk_id": "quantity-schedule.md#L10", "text": D05_SCHEDULE_L10}
    def response(claim):
        return ("A2.extract", {"items": [item(claim, "S1", D05_SCHEDULE_L10)]})
    good = "확정 주문은 0개입니다."
    row, = extract(Scripted(response("확정 주문은 2,000개입니다."), response(good)), [source])
    assert row["text"] == good


def test_distinct_confirmed_orders_can_coexist_with_a_zero_order():
    quote = "이전 확정주문0. 이번 확정주문 2,000개."
    claim = "이번 확정 주문은 2,000개입니다."
    row, = extract(Scripted(("A2.extract", {"items": [item(claim, "S1", quote)]})),
                   [{"chunk_id": "orders", "text": quote}])
    assert row["text"] == claim


def test_comparison_pairs_outside_the_input_are_dropped_not_fatal():
    # 작은 자가 모델이 없는 ID · 같은 ID 쌍을 섞어 내도 나머지 비교(R001 = R002, R002 ↔ R003)는 살린다.
    client = Scripted(
        ("A2.extract", {"items": [item("7일까지 회신", "S1", "7일까지 회신"),
                                  item("회신 기한 7일", "S2", "기한은 7일"),
                                  item("9일까지 회신", "S3", "9일까지 회신")]}),
        ("A2.consolidate", {"equivalent": [{"left": "R001", "right": "R002"}, {"left": "R009", "right": "R001"},
                                           {"left": "R003", "right": "R003"}],
                            "conflicting": [{"left": "R002", "right": "R003"}, {"left": "R002", "right": "S9"}]}),
    )
    result = extract(client, [
        {"chunk_id": "email", "text": "7일까지 회신 바랍니다.", "origins": [{"lines": "L3"}]},
        {"chunk_id": "excel", "text": "답변 기한은 7일", "origins": [{"cells": "C5"}]},
        {"chunk_id": "attachment", "text": "9일까지 회신 바랍니다."},
    ])
    first, second = result
    assert [c["chunk_id"] for c in first["citations"]] == ["email", "excel"]
    assert first["conflict_ids"] == [second["requirement_id"]]


@pytest.mark.parametrize(("quote", "summary", "accepted"), [
    ("샘플60, 연30,000 예상·양산2,500/로트.", "샘플 60개, 연 30,000개 예상·양산 2,500개/로트.", True),
    ("확정주문0.", "확정주문은 0개이고, 진행 전입니다.", True),
    ("전량2,000개1회 공급", "전량 2,000개 1회 공급", True),
    ("샘플60, 양산2,500/로트.", "샘플 2,500개를 공급한다.", False),
    ("샘플60 mm", "샘플 60개가 필요합니다.", False),
    ("확정주문0.", "검사시편은 0개입니다.", False),
])
def test_quantity_notation_preserves_role(quote, summary, accepted):
    issues = []
    rows = extract(Scripted(("A2.extract", {"items": [item(summary, "S1", quote)]})),
                   [{"chunk_id": "mail", "text": quote}], pending=issues)
    assert bool(rows) is accepted
    assert bool(issues) is not accepted


@pytest.mark.parametrize(("summary", "accepted"), [
    ("x방향 62±0.20 mm", True),
    ("x방향 62±0.12 mm", False),
    ("x방향 63±0.20 mm", False),
])
def test_axis_list_with_trailing_unit(summary, accepted):
    from optidocu.a_pipeline.a2 import _check_drawing_summary
    quote = "x방향 62±0.20, y방향 28±0.12, x=0 쪽 한쪽 플랜지 높이 z방향 12±0.20 mm."
    if accepted:
        _check_drawing_summary(summary, quote)
    else:
        with pytest.raises(ValueError, match="치수"):
            _check_drawing_summary(summary, quote)


def test_bad_drawing_item_and_bad_schema_do_not_erase_the_valid_sibling():
    quote = "도면 B, 홀 5 mm"
    valid = item("도면 B", "S1", "도면 B", "drawing_identity")
    invalid = item("홀 5 mm를 검사", "S1", "홀 5 mm", "requirement")
    issues = []
    rows = extract(Scripted(("A2.extract", {"items": [invalid, {"kind": 42}, valid]})),
                   [{"chunk_id": "page1", "document_id": "doc", "filename": "drawing.md",
                     "origins": [{"lines": "L9"}], "text": quote, "is_drawing": True}], pending=issues)
    assert [r["text"] for r in rows] == ["도면 B"]
    assert len(issues) == 2
    assert issues[0]["proposed_citation"]["quote"] == "홀 5 mm"
    assert issues[0]["origins"] == [{"lines": "L9"}]
    assert all(w["status"] == "pending_review" for w in issues)


def test_bad_equivalence_is_quarantined_by_group():
    quotes = ["샘플 수량 13개.", "샘플 수량 29개.", "검사 방법 회신"]
    candidates = [item(q, f"S{i}", q) for i, q in enumerate(quotes, 1)]
    client = Scripted(("A2.extract", {"items": candidates}), ("A2.consolidate", {
        "equivalent": [{"left": "R001", "right": "R002"}], "conflicting": []}))
    issues = []
    rows = extract(client, [{"text": q, "chunk_id": str(i)} for i, q in enumerate(quotes)], pending=issues)
    assert [r["text"] for r in rows] == [quotes[2]]
    assert [w["text"] for w in issues] == quotes[:2]


@pytest.mark.parametrize('count, due', [(2400, '11/21'), (375, '03/14')])
def test_shipment_requires_evidence_for_quantity_and_requested_date(count, due):
    request = f'{due} 도착 희망, 확약 가능일은 공급자가 회신.'
    schedule = f'첫 출하 {count:,}개, 도착 희망 {due}.'
    sources = [{'chunk_id': 'request', 'text': request}, {'chunk_id': 'schedule', 'text': schedule}]
    claim = item(f'첫 출하 {count:,}개의 {due} 도착을 희망하며 확약 가능일 회신을 요청한다.', 'S1', request)
    for extra, valid in [([], False), ([{'source_id': 'S2', 'quote': schedule}], True),
                         ([{'source_id': 'S2', 'quote': '다른 출하 999개'}], False)]:
        pending = []
        client = Scripted(('A2.extract', {'items': [dict(claim, supporting_citations=extra)]}))
        rows = extract(client, sources, pending=pending)
        if valid:
            assert not pending
            assert [c['chunk_id'] for c in rows[0]['citations']] == ['request', 'schedule']
        else:
            assert pending and not rows


@pytest.mark.parametrize("other, expected_rows", [
    ("첫 양산은 12월 12일 B-RECV 도착을 희망한다.", 2),
    ("샘플은 11월 14일 C-RECV 도착을 희망한다.", 2),
    ("샘플은 11월 14일 B-RECV 도착을 확약한다.", 2),
    ("샘플은 11월 14일 B-RECV 도착을 희망합니다.", 1),
])
def test_equivalence_preserves_each_delivery_schedule(other, expected_rows):
    first = "샘플은 11월 14일 B-RECV 도착을 희망한다."
    sources = [{"chunk_id": "mail", "text": first}, {"chunk_id": "table", "text": other}]
    client = Scripted(("A2.extract", {"items": [item(first, "S1", first), item(other, "S2", other)]}),
                      ("A2.consolidate", {"equivalent": [{"left": "R001", "right": "R002"}], "conflicting": []}))
    rows = extract(client, sources)
    assert len(rows) == expected_rows
    assert {cite["chunk_id"] for row in rows for cite in row["citations"]} == {"mail", "table"}


def test_model_cannot_merge_date_request_away():
    first = '03/14 도착 희망.'
    second = '03/14 도착을 희망하며 공급자는 가능일을 회신해야 한다.'
    client = Scripted(('A2.extract', {'items': [item(first, 'S1', first), item(second, 'S2', second)]}),
                      ('A2.consolidate', {'equivalent': [{'left': 'R001', 'right': 'R002'}], 'conflicting': []}))
    rows = extract(client, [{'chunk_id': 'mail', 'text': first}, {'chunk_id': 'table', 'text': second}])
    assert [r['text'] for r in rows] == [first, second]


def customer_delivery_row(value, applicability="L01/L02"):
    return {"chunk_id": "table#L3", "filename": "rfq.md", "role": "attachment", "kind": "table_row",
            "table_header": ["요구ID", "요구 내용", "적용"],
            "text": f"요구ID: R17 · 요구 내용: {value} · 적용: {applicability}"}


def test_restore_missed_desired_arrival_and_keep_invalid_candidate_pending():
    source = customer_delivery_row("샘플 4/12·첫 양산 5/15 X-RECV 도착 희망")
    altered = source["text"].replace("희망", "흐름")
    pending = []
    row, = extract(Scripted(("A2.extract", {"items": [item(altered, "S1", altered)]})), [source], pending=pending)
    assert row["response_required"] and row["text"] == source["text"]
    assert [(c["chunk_id"], c["quote"]) for c in row["citations"]] == [(source["chunk_id"], source["text"])]
    assert [p["text"] for p in pending] == [altered]


def test_keep_explicit_date_reply_if_model_only_extracted_customer_wish():
    source = customer_delivery_row("4/12 X-RECV 도착 희망", "확약일은 A 회신 요청")
    candidate = item("4/12 X-RECV 도착을 희망한다.", "S1", "4/12 X-RECV 도착 희망")
    compare = {"equivalent": [{"left": "R001", "right": "R002"}], "conflicting": []}
    rows = extract(Scripted(("A2.extract", {"items": [candidate]}), ("A2.consolidate", compare)), [source])
    assert any(row["text"] == source["text"] and row["response_required"] for row in rows)


def test_delivery_terms_covered_by_two_model_rows_need_no_copy():
    source = customer_delivery_row("샘플 4/12·첫 양산 5/15 X-RECV 도착 희망")
    texts = ["샘플은 4/12 X-RECV 도착을 희망한다.", "첫 양산은 5/15 X-RECV 도착을 희망한다."]
    claims = [item(text, "S1", source["text"]) for text in texts]
    rows = extract(Scripted(("A2.extract", {"items": claims}),
                            ("A2.consolidate", {"equivalent": [], "conflicting": []})), [source])
    assert [row["text"] for row in rows] == texts


@pytest.mark.parametrize("changes", [
    {"section": ["참고용 예시"]}, {"role": "supporting"}, {"kind": "paragraph"},
    {"table_header": ["예시ID", "요구 내용", "적용"]},
    {"text": "요구ID: R17 · 요구 내용: 샘플 4/12 X-RECV 도착 희망 · 적용: 취소"},
    {"text": "요구ID: R17 · 요구 내용: 샘플 4/12 X-RECV 도착 희망 · 적용: 이번 견적에서 제외"},
])
def test_do_not_restore_delivery_terms_from_reference_or_unidentified_table(changes):
    source = {**customer_delivery_row("샘플 4/12 X-RECV 도착 희망"), **changes}
    assert not extract(Scripted(("A2.extract", {"items": []})), [source])


@pytest.mark.parametrize(('quote', 'supported'), [
    ('구멍 지름 φ9.2', False),
    ('구멍 지름 φ9.20±0.070', True),
])
def test_drawing_label_tolerance_without_unit(quote, supported):
    from optidocu.a_pipeline.a2 import _check_drawing_summary

    summary = '구멍 지름 φ9.2±0.07'
    if supported:
        _check_drawing_summary(summary, quote)
    else:
        with pytest.raises(ValueError, match='공차'):
            _check_drawing_summary(summary, quote)


@pytest.mark.parametrize(('left', 'right', 'count'), [
    ('기록에 온도·압력을 적는다.', '기록에 온도·압력·습도를 적는다.', 2),
    ('시험 결과를 회신한다.', '시험 결과를 설비별로 구분하여 회신한다.', 2),
    ('기록에 온도·압력을 적는다.', '온도·압력을 기록한다.', 1),
])
def test_equivalence_keeps_extra_fields_and_actions(left, right, count):
    candidates = [item(left, 'S1', left), item(right, 'S2', right)]
    client = Scripted(('A2.extract', {'items': candidates}), ('A2.consolidate', {
        'equivalent': [{'left': 'R001', 'right': 'R002'}], 'conflicting': [],
    }))
    result = extract(client, [{'chunk_id': 'mail', 'text': left}, {'chunk_id': 'spec', 'text': right}])
    assert len(result) == count
    if count == 2:
        assert [row['text'] for row in result] == [left, right]


@pytest.mark.parametrize("embedded,expected", [(["svg-a"], True), (["svg-b"], False)])
def test_omitted_drawing_use_note_follows_explicit_document_reference(embedded, expected):
    demand = "홀 치수를 검토하십시오."
    note = "치수표 우선 · 시험 성공결과 아님"
    client = Scripted(("A2.extract", {"items": [item(demand, "S1", demand)]}),
                      ("A2.extract", {"items": []}),
                      ("A2.consolidate", {"equivalent": [], "conflicting": []}))
    rows = extract(client, [{"chunk_id": "spec", "document_id": "spec", "text": demand,
                             "embedded_drawing_ids": embedded},
                            {"chunk_id": "note", "document_id": "svg-a", "text": note, "is_drawing": True}])
    request, condition = rows
    assert condition["text"] == note and not condition["response_required"]
    assert (condition["requirement_id"] in request["source_requirement_ids"]) == expected


def test_drawing_report_keeps_explicit_record_obligation_with_source():
    from optidocu.a_pipeline.a2 import _drawing_report_rows
    text = "홀 간격은 12 mm이다. 측정값을 검사보고서에 기록한다."
    rows = list(_drawing_report_rows([{"id": "drawing", "text": text}],
                {"drawing": {"chunk_id": "L8", "text": text}}, {"drawing": [text]}))
    assert [(r["kind"], r["text"], r["citations"][0]["chunk_id"]) for r in rows] == [
        ("requirement", "측정값을 검사보고서에 기록한다.", "L8")]


@pytest.mark.parametrize("model_quote", [None, "치수를 성적서에 기록한다."])
def test_drawing_report_example_does_not_become_a_current_requirement(model_quote):
    obsolete = "폐기된 Rev A의 지시 예시: 치수를 성적서에 기록한다."
    current = "외경을 검사보고서에 기록한다."
    candidates = [item(model_quote, "S1", model_quote)] if model_quote else []
    source = {"chunk_id": "drawing", "is_drawing": True, "text": obsolete + "\n" + current}
    rows = extract(Scripted(("A2.extract", {"items": candidates})), [source])
    assert [(r["text"], r["response_required"]) for r in rows] == [(current, True)]


def test_labelled_package_count_preserves_units_and_rejects_swapped_roles():
    from optidocu.a_pipeline.a2 import _check_summary
    refs = [{"quote": "도착 희망: 8월 17일 · 양품수량: 480개 · 상자수: 12"}]
    _check_summary("양품 480개, 상자 12개", refs)
    _check_summary("박스 12개", [{"quote": "양품 480개를 12상자로 나누어 출하"}])
    with pytest.raises(ValueError):
        _check_summary("상자 480개", [{"quote": "양품수량: 480개"}])
    with pytest.raises(ValueError):
        _check_summary("양품 12개, 상자 480개", refs)
    with pytest.raises(ValueError):
        _check_summary("상자 13개", refs)
    with pytest.raises(ValueError):
        _check_summary("상자 12개", [{"quote": "상자 12개월 보관"}])


def test_distinct_schedule_codes_in_same_table_have_distinct_row_keys():
    from optidocu.a_pipeline.a2 import _table_row_keys
    sources = [{"chunk_id": str(i), "document_id": "schedule", "kind": "table_row",
                "locator": {"start": i, "end": i}, "table_header": ["일정번호", "상자수"],
                "text": f"일정번호: DEL-{i} · 상자수: 12"} for i in [8, 9]]
    keys = _table_row_keys(sources)
    assert keys['8'][0][1] == keys['9'][0][1]
    assert keys['8'][0][2] != keys['9'][0][2]


def test_extraneous_count_preserves_complete_customer_requirement_row():
    quote = "요구ID: P17 · 요구 내용: 개별 포장 및 검사일 라벨 부착 · 대상: 샘플"
    client = Scripted(("A2.extract", {"items": [item("800개 개별 포장 및 검사일 라벨 부착", "S1", quote)]}))
    pending = []
    row, = extract(client, [{"chunk_id": "packing", "text": quote}], pending=pending)
    assert row["text"] == quote
    assert row["citations"][0]["quote"] == quote
    assert row["response_required"] and not pending


@pytest.mark.parametrize("part,first,second,process", [
    ("감속기", "외경", "경도", "열처리"),
    ("커넥터", "길이", "폭", "세척"),
])
def test_partial_drawing_timing_is_linked_as_reference(part, first, second, process):
    asked = f"{part}의 {process} 후 도면 {first}을 검사한다."
    drawing = f"{first}은 {process} 후, {second}는 {process} 전 검사한다."
    client = Scripted(("A2.extract", {"items": [item(asked, "S1", asked)]}),
                      ("A2.extract", {"items": [item(drawing, "S2", drawing, "source_condition")]}))
    pending = []
    row, = extract(client, [{"chunk_id": "request", "text": asked},
                            {"chunk_id": "note", "filename": "part.md", "is_drawing": True, "text": drawing}], pending=pending)
    ref, = row["drawing_review_references"]
    assert row["text"] == asked and row["response_required"]
    assert ref["chunk_id"] == "note" and ref["quote"] == drawing
    assert second in pending[0]["detail"]


def test_requested_inspection_timing_is_retained_with_both_sources():
    asked = "슬리브 외경과 경도의 열처리 전후 검사 가능 여부를 회신해 주세요."
    drawing = "외경은 열처리 후, 경도는 열처리 전 검사한다."
    client = Scripted(
        ("A2.extract", {"items": [item(asked, "S1", asked)]}),
        ("A2.extract", {"items": [item(drawing, "S2", drawing, "drawing_review",
                                      {"source_id": "S1", "quote": asked})]}),
        ("A2.consolidate", {"equivalent": [{"left": "R001", "right": "R002"}], "conflicting": []}),
    )
    pending = []
    row, = extract(client, [{"chunk_id": "mail", "text": asked},
                            {"chunk_id": "drawing", "is_drawing": True, "text": drawing}], pending=pending)
    assert row["response_required"] and drawing in row["text"] and not pending
    assert {c["chunk_id"] for c in row["citations"]} == {"mail", "drawing"}
@pytest.mark.parametrize("feature", ["H8", "S14"])
def test_omitted_dimension_stays_visible_for_review(feature):
    line = f"특성: {feature} · 전개 x: 23 · 전개 y: 59 · 형식·공칭mm: φ8.5"
    source = {"chunk_id": "drawing", "text": line, "is_drawing": True}
    for summary, flagged in [(line, False), (line.replace(feature, "H1"), True)]:
        from optidocu.a_pipeline.a2 import _review_explicit_fields
        pending = []
        _review_explicit_fields([{"text": summary, "citations": [{"chunk_id": "drawing"}]}],
                                {"S1": source}, pending)
        assert bool(pending) == flagged
        if flagged:
            assert pending[0]["proposed_citation"]["quote"] == line


def test_process_codes_can_be_covered_in_separate_rows():
    from optidocu.a_pipeline.a2 import _review_explicit_fields
    source = {"chunk_id": "spec", "text": "공정 RT-Z1, 검사 IP-K2, 표면사양 FS-R3."}
    rows = [{"text": c, "citations": [{"chunk_id": "spec"}]} for c in ("공정 RT-Z1", "검사 IP-K2", "표면사양 FS-R3")]
    pending = []
    _review_explicit_fields(rows, {"S1": source}, pending)
    assert not pending
    _review_explicit_fields(rows[1:], {"S1": source}, pending)
    assert "RT-Z1" in pending[0]["detail"]


@pytest.mark.parametrize("source,is_drawing", [
    ("특성: Z9 · 전개 x: 21 · 전개 y: 73 · 형식·공칭mm: φ7", True),
    ("공정 RT-Z90-R2, 검사 IP-U4, 표면사양 FS-T8.", False),
])
def test_omitted_explicit_condition_is_available_to_the_downstream_question(source, is_drawing):
    from optidocu.a_pipeline.a3 import _questions
    demand = "첨부 사양으로 검토해 회신해 주세요."
    items = [item(demand, "S1", demand)]
    responses = [("A2.extract", {"items": items})]
    if is_drawing:
        responses.append(("A2.extract", {"items": []}))
    responses.append(("A2.consolidate", {"equivalent": [], "conflicting": [],
                       "dependencies": [{"requirement_id": "R001", "condition_id": "R002"}]}))
    pending = []
    rows = extract(Scripted(*responses), [{"chunk_id": "request", "text": demand},
                   {"chunk_id": "spec", "text": source, "is_drawing": is_drawing}], pending=pending)
    requirement, condition = rows
    assert condition["text"] == condition["citations"][0]["quote"] == source
    assert not condition["response_required"] and not pending
    assert condition["requirement_id"] in requirement["source_requirement_ids"]

    class Reviewer:
        def complete(self, stage, prompt, payload, schema):
            assert source in str(payload)
            return schema.model_validate({"questions": [{"requirement_id": "R001", "question": demand,
                "review_points": [{"requirement_id": "R001", "kind": "customer", "text": demand,
                                  "reason": "명시된 요청", "source_requirement_ids": ["R001", "R002"]}]}]})

    assert _questions(Reviewer(), rows)


@pytest.mark.parametrize("subject,verb", [("진동시험", "지정"), ("진동 시험", "요청"), ("검사성적서", "첨부")])
def test_status_is_scoped_to_named_subject_and_customer(subject, verb):
    from optidocu.a_pipeline.a2 import _explicit_statuses

    name = subject.replace(" ", "")
    particle = "를" if subject.endswith("서") else "을"
    assert _explicit_statuses(f"이번 요청에는 별도의 {subject}{particle} {verb}하지 않습니다.")[name] == {False}
    assert _explicit_statuses(f"고객이 {subject}{particle} {verb}합니다.")[name] == {True}
    assert not _explicit_statuses(f"이전 요청에는 {subject}{particle} {verb}합니다.")
    assert not _explicit_statuses(f"{subject}{particle} {verb}합니까?")


@pytest.mark.parametrize("quote,partial", [
    ("검사표에 온도와 습도를 기록하십시오.", "검사표에 온도를 기록하십시오."),
    ("회차와 작업자를 일지에 기재하십시오.", "일지에 작업자를 기재하십시오."),
])
def test_preserve_enumerated_record_fields(quote, partial):
    model = Scripted(("A2.extract", {"items": [item(partial, "S1", quote)]}))
    row, = extract(model, [{"chunk_id": "doc", "text": quote}])
    assert quote in row["text"] and row["citations"][0]["quote"] == quote


@pytest.mark.parametrize(("order", "expected"), [
    ("확정 주문 0", "확정 주문 수량은 0개입니다."),
    ("확정 주문 수량 미기재", ""),
    ("샘플 발주 0개", "샘플 발주 수량은 0개입니다."),
    ("확정 주문 0.5개", ""),
    ("확정 주문 0개가 아닙니다", ""),
])
def test_quoted_zero_order_in_requirement_body(order, expected):
    quote = f"견적 수량 350개, {order}."
    body = "견적 수량은 350개입니다."
    client = Scripted(("A2.extract", {"items": [item(body, "S1", quote)]}))
    row, = extract(client, [{"chunk_id": "quote", "text": quote}])
    assert row["text"] == (body + " " + expected).rstrip()
    assert row["citations"][0]["quote"] == quote


@pytest.mark.parametrize(("body", "restored"), [
    ("추가 350개는 기존 주문과 별개입니다.", True),
    ("기존 주문 350개에 대해 문의합니다.", False),
])
def test_abbreviated_additional_quantity_preserves_its_order_status(body, restored):
    quote = "추가견적총량350개, 확정주문0. 기존 주문 350개와 별개입니다."
    client = Scripted(("A2.extract", {"items": [item(body, "S1", quote)]}))
    row, = extract(client, [{"chunk_id": "quote", "text": quote}])
    assert ("확정주문 수량은 0개" in row["text"]) == restored


@pytest.mark.parametrize(("body", "missing"), [
    ("제출기한은 금요일입니다.", ["팩스로 B-QA에 송부.", "검사 보고서와 비용 명세서 형식."]),
    ("팩스로 B-QA에 제출하고 검사 보고서를 냅니다.", ["검사 보고서와 비용 명세서 형식."]),
    ("팩스로 B-QA2에 제출하고 검사 보고서와 비용 명세서를 냅니다.", ["팩스로 B-QA에 송부."]),
    ("팩스로 B-QA에 제출하고 검사 보고서와 비용 명세서를 냅니다.", []),
])
def test_submission_conditions_are_checked_against_body(body, missing):
    source = "제출기한은 금요일입니다. 팩스로 B-QA에 송부. 검사 보고서와 비용 명세서 형식."
    client = Scripted(("A2.extract", {"items": [item(body, "S1", source)]}))
    pending = []
    extract(client, [{"chunk_id": "request", "text": source}], pending=pending)
    assert [p["proposed_citation"]["quote"] for p in pending] == missing


@pytest.mark.parametrize("merge", [False, True])
def test_submission_coverage_after_consolidation(merge):
    deadline = "회신기한은 금요일입니다."
    route = "전자우편으로 검토팀에 송부."
    forms = "제안서 및 결과 보고서 양식."
    source = " ".join([deadline, route, forms])
    candidates = [item(text, "S1", source) for text in [deadline, route, "제안서 제출", "결과 보고서 제출"]]
    equivalent = [{"left": "R001", "right": "R002"}] if merge else []
    client = Scripted(("A2.extract", {"items": candidates}),
                      ("A2.consolidate", {"equivalent": equivalent, "conflicting": []}))
    pending = []
    extract(client, [{"chunk_id": "request", "text": source}], pending=pending)
    assert [p["text"] for p in pending] == ([route] if merge else [])


@pytest.mark.parametrize('summary, missing', [
    ('초도 부품을 보내 주세요.', True),
    ('초도부품, 검사 사진을 보내 주세요.', True),
    ('시험 기록과 검사사진 및 초도 부품을 보내 주세요.', False),
])
def test_listed_submission_body_coverage(summary, missing):
    source = '요구ID: A17 · 내용: 초도 부품, 검사 사진 및 시험 기록 · 제출 시점: 입고 시'
    client = Scripted(('A2.extract', {'items': [item(summary, 'S1', source)]}))
    pending = []
    extract(client, [{'chunk_id': 'row17', 'text': source}], pending=pending)
    assert [(p['chunk_id'], p['proposed_citation']['quote']) for p in pending] == (
        [('row17', source)] if missing else [])
    if missing:
        assert '시험 기록' in pending[0]['detail']


def test_thousands_separator_is_not_a_submission_list():
    source = '요구ID: B5 · 내용: 1,000개 · 제출 시점: 입고 시'
    client = Scripted(('A2.extract', {'items': [item('입고 수량을 확인해 주세요.', 'S1', source)]}))
    pending = []
    extract(client, [{'chunk_id': 'request', 'text': source}], pending=pending)
    assert not pending


def test_listed_submission_checks_each_source_line():
    from optidocu.a_pipeline.a2 import _review_submission_coverage

    line = '내용: 검사 기록, 검사 사진 · 제출 시점: 입고 시'
    other = '별도 품번의 검사 사진'
    source = {'chunk_id': 'table', 'text': line + chr(10) + other}
    rows = [{'kind': 'requirement', 'text': text, 'citations': [{'chunk_id': 'table', 'quote': quote}]}
            for text, quote in [('검사 기록 제출', line), ('검사 사진 제출', other)]]
    pending = []
    _review_submission_coverage(rows, {'S1': source}, pending)
    assert len(pending) == 1
    assert pending[0]['proposed_citation']['quote'] == line
    assert pending[0]['detail'].endswith('검사 사진')
    rows[1]['citations'][0]['quote'] = line
    pending = []
    _review_submission_coverage(rows, {'S1': source}, pending)
    assert not pending


def test_same_paragraph_exclusion_keeps_its_own_quote():
    main = "표면 검사 방법을 회신한다."
    excluded = "이번 요청에는 별도의 염수분무시험을 지정하지 않는다."
    source = {"chunk_id": "spec", "text": main + " " + excluded}
    row, = extract(Scripted(("A2.extract", {"items": [item(main, "S1", main)]})), [source])
    assert excluded in row["text"]
    assert any(c["quote"] == excluded for c in row["citations"])


def test_quantity_stages_leave_same_stage_disputes_intact():
    from optidocu.a_pipeline.a2 import _separate_quantity_stages

    def row(key, meaning):
        return {"citations": [{"filename": "schedule", "chunk_id": key, "quote": f"수량의 뜻: {meaning} · 수량: 32개"}]}

    sample = row("a", "시제품 납품양품")
    forecast = row("b", "후속 양산전망")
    assert _separate_quantity_stages(sample, forecast)
    assert not _separate_quantity_stages(sample, row("b", "시제품 납품양품"))
