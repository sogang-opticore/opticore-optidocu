import pytest

from optidocu.a_pipeline.a4 import draft_reply, submit_reply


class Model:
    def __init__(self, statements, questions=()):
        self.statements = statements
        self.questions = list(questions)

    def complete(self, stage, prompt, payload, schema):
        assert stage == "A4.draft"
        return schema(statements=self.statements, open_questions=self.questions)


QUESTION = {"question_id": "Q1", "requirement_id": "R1", "question": "현재 검사 가능 범위는?",
            "status": "confirmed", "primary_department": "시험실", "support_departments": ["개발"]}
HIT = {"evidence_id": "hist:23", "text": "지난 시험에서는 12개를 검사했다.", "kind": "historical_reply",
       "case_id": "case23", "revision": "B", "locator": "L14", "target": "다른 부품"}


def statement(basis, quote):
    return {"basis": basis, "text": "기존 시험에서 검사한 수량은 12개입니다.",
            "citations": [{"source_id": HIT["evidence_id"], "quote": quote}]}


def draft(model):
    return draft_reply(model, question=QUESTION, department="시험실", rfq_chunks=[], evidence=[HIT])


def test_history_is_draft_precedent_and_retains_original_evidence():
    answer = draft(Model([statement("precedent", "12개를 검사했다.")]))
    assert answer["status"] == "draft" and answer["open_questions"]
    citation, = answer["statements"][0]["citations"]
    source, = [s for s in answer["sources"] if s["source_id"] == citation["source_id"]]
    assert (source["case_id"], source["revision"], source["locator"]) == ("case23", "B", "L14")
    assert citation["quote"] == "12개를 검사했다." and citation["quote"] in source["text"]
    assert source["use_label"] == "참고한 자료"
    assert answer["statements"][0]["basis"] == "precedent"
    assert "[과거 사례]" in answer["draft_text"]


@pytest.mark.parametrize("basis, quote", [
    ("company_document", "12개를 검사했다."), ("precedent", "20개를 검사했다.")])
def test_rejects_unattributable_or_upgraded_statement(basis, quote):
    result = draft(Model([statement(basis, quote)]))
    assert not result["statements"] and result["open_questions"]


def test_precedent_quote_cannot_support_a_current_capability_claim():
    row = statement("precedent", "12개를 검사했다.")
    row["text"] = "이번에도 12개를 검사할 수 있습니다."

    answer = draft(Model([row]))
    fact, = answer["statements"]
    assert fact["basis"] == "precedent" and fact["citations"] == row["citations"]
    assert "case23 · L14" in fact["text"] and row["citations"][0]["quote"] in fact["text"]
    assert row["text"] not in answer["draft_text"]
    question, = answer["open_questions"]
    assert "시험실" in question and "12개" in question and "검토안" in question
    assert answer["status"] == "draft" and "[확인 필요]" in answer["draft_text"]


@pytest.mark.parametrize(("count", "kept"), [(12, True), (20, False)])
def test_historical_inspection_quantity_matches_cited_count(count, kept):
    row = statement("precedent", "12개를 검사했다.")
    row["text"] = f"기존 시험에서 검사한 수량은 {count}개입니다."
    answer = draft(Model([row]))
    assert (row["text"] in answer["draft_text"]) == kept
    if not kept:
        assert not answer["statements"]
        assert any("과거 검사 수량" in question for question in answer["open_questions"])


def test_shipment_quantity_cannot_support_historical_inspection_count():
    quote = "제품 12개를 출하했다."
    row = {**statement("precedent", quote), "text": "당시 12개를 검사했습니다."}
    answer = draft_reply(Model([row]), question=QUESTION, department="시험실",
                         rfq_chunks=[], evidence=[{**HIT, "text": quote}])
    assert not answer["statements"]
    assert any("과거 검사 수량" in question for question in answer["open_questions"])


@pytest.mark.parametrize(("claim", "confirm"), [
    ("과거 포장 수량은 50개/상자였습니다.", False),
    ("이번 납품은 50개/상자로 포장합니다.", True),
    ("이번에도 상자당 50개씩 담겠습니다.", True),
    ("이번에도 50개씩 담겠습니다.", True),
    ("이번에도 상자당 50개씩 포장할 수 있나요?", False),
    ("이번에도 상자당 50개로 포장할지 확인이 필요합니다.", False),
])
def test_historical_pack_count_requires_confirmation(claim, confirm):
    hit = {**HIT, "case_id": "H05", "locator": "L26", "text": "50개/상자, 부분상자 표시"}
    row = {**statement("precedent", "50개/상자"), "text": claim}
    answer = draft_reply(Model([row]), question=QUESTION, department="시험실",
                         rfq_chunks=[], evidence=[hit])
    fact, = answer["statements"]
    assert fact["citations"] == row["citations"]
    if confirm:
        assert claim not in answer["draft_text"]
        question, = answer["open_questions"]
        assert all(part in question for part in ("H05", "L26", "50개/상자", "시험실", "?"))
    else:
        assert fact["text"] == claim


def test_submission_is_explicit_department_response_and_evidence_selection():
    preview = draft(Model([]))
    with pytest.raises(ValueError):
        submit_reply(preview, department="타부서", submitted_by="a", answer="검토 완료")
    with pytest.raises(ValueError):
        submit_reply(preview, department="시험실", submitted_by=" ", answer="검토 완료")
    with pytest.raises(ValueError):
        submit_reply(preview, department="시험실", submitted_by="a", answer="검토 완료", evidence_ids=["unknown"])
    submitted = submit_reply(preview, department="시험실", submitted_by="tester", answer="추가 시료가 필요합니다.",
                             status="needs_clarification", evidence_ids=["hist:23"])
    assert submitted["answer_status"] == "needs_clarification"
    assert submitted["submitted_by"] == "tester"
    assert preview["status"] == "draft" and submitted["status"] == "submitted"


def test_unconfirmed_assignment_cannot_produce_reply():
    with pytest.raises(ValueError):
        draft_reply(Model([]), question={**QUESTION, "status": "proposed"}, department="시험실",
                    rfq_chunks=[], evidence=[])


@pytest.mark.parametrize(("scope", "target", "rfq_target", "cite_rfq", "eligible", "usable"), [
    ("company_wide", "", "AL-230", False, True, True),
    ("specific", "AL-230", "AL-230", True, True, True),
    ("specific", "AL-230", "AL-230", False, True, False),
    ("specific", "AL-230", "AL-230-A", True, False, False),
    ("specific", "AL-230", "AL-230.B", True, False, False),
    ("specific", "AL-230", "UQ-201", True, False, False),
    ("specific", "가공 부품", "가공 부품", True, False, False),
    ("specific", "", "AL-230", True, False, False),
    (None, "AL-230", "AL-230", True, False, False),
])
def test_company_document_scope_requires_a_declared_evidenced_target(scope, target, rfq_target, cite_rfq, eligible, usable):
    src = {"chunk_id": "new", "text": f"검사 대상: {rfq_target}."}
    hit = {**HIT, "kind": "company_document", "scope_kind": scope, "target": target, "title": "검사 기준"}
    row = statement("company_document", "12개를 검사했다.")
    if cite_rfq:
        row["citations"].append({"source_id": "new", "quote": src["text"]})

    class Inspect(Model):
        def complete(self, stage, prompt, payload, schema):
            sent = next(s for s in payload["sources"] if s["source_id"] == hit["evidence_id"])
            assert ("text" in sent) == eligible
            assert sent["title"] == "검사 기준"
            return super().complete(stage, prompt, payload, schema)

    draft = draft_reply(Inspect([row]), question=QUESTION, department="시험실", rfq_chunks=[src], evidence=[hit])
    assert bool(draft["statements"]) == usable
    if not usable:
        assert draft["open_questions"] and "12개" not in draft["draft_text"]

def test_submission_preserves_selected_sources_and_labels_their_use():
    rfq = {"chunk_id": "rfq", "text": "검사 대상: UQ-201."}
    standard = {**HIT, "kind": "company_document", "scope_kind": "specific"}
    sources = [HIT, {**standard, "evidence_id": "other", "target": "AL-230"},
               {**standard, "evidence_id": "match", "target": "UQ-201"}]
    preview = draft_reply(Model([]), question=QUESTION, department="시험실",
                          rfq_chunks=[rfq], evidence=sources)
    keys = ["other", "hist:23", "rfq", "match"]
    reply = submit_reply(preview, department="시험실", submitted_by="tester",
                         answer="추가 시료가 필요합니다.", evidence_ids=keys + ["other"])
    expected = ["참고한 자료", "참고한 자료", "이번 회신의 근거", "이번 회신의 근거"]
    assert reply["evidence_ids"] == keys
    assert reply["selected_sources"] == [dict(source_id=k, use_label=v) for k, v in zip(keys, expected)]
    draft_labels = {s["source_id"]: s["use_label"] for s in preview["sources"]}
    assert [draft_labels[k] for k in keys] == expected


@pytest.mark.parametrize(("reviews", "expected"), [
    ([("keep", "")], "검수 후 75개 예약 제안"),
    ([("rewrite", "검수 후 75개 예약 제안"), ("keep", "")], "검수 후 75개 예약 제안"),
    ([("rewrite", "예약 완료"), ("rewrite", "예약 제안")], None),
    ([("hold", "")], None),
])
def test_reviews_only_historical_statement(reviews, expected):
    history = dict(HIT, text="검수 후 75개 예약 제안")
    original = history["text"] if reviews[0][0] == "keep" else "75개 예약 완료"
    row = dict(statement("precedent", history["text"]), text=original)
    pending = iter(reviews)

    class Reviewer(Model):
        def complete(self, stage, prompt, payload, schema):
            if stage == "A4.draft":
                return super().complete(stage, prompt, payload, schema)
            assert stage == "A4.history_review"
            decision, text = next(pending)
            return schema(decision=decision, text=text)

    result = draft_reply(Reviewer([row]), question=QUESTION, department="시험실",
                         rfq_chunks=[], evidence=[history])
    assert [r["text"] for r in result["statements"]] == ([expected] if expected else [])
    if not expected:
        assert result["open_questions"]


def test_decimal_quantity_and_month_day_boundary():
    from optidocu.a_pipeline.a4 import _ambiguous_date_quantity

    assert _ambiguous_date_quantity("예약 0.3개", [{"text": "예약0.3/18 서명"}])
    assert not _ambiguous_date_quantity("예약 0개, 3월 18일", [{"text": "예약0.3/18 서명"}])
    assert not _ambiguous_date_quantity("검사 결과 0.3 mm", [{"text": "검사 결과 0.3 mm"}])


def test_history_review_checks_both_reservation_conditions_and_execution_status():
    from optidocu.a_pipeline.a4 import _unsupported_history_claim
    reservation = [{"text": "PO일치·A수주확인후해당40개를예약"}]
    assert _unsupported_history_claim("수주 확인 후 40개를 예약한다", reservation)
    assert not _unsupported_history_claim("PO 일치 및 수주 확인 후 40개를 예약한다", reservation)
    zero = [{"text": "수주전예약0.9/26PO일치·A수주확인후해당40개를예약"}]
    assert _unsupported_history_claim("수주 전 예약 40개. PO 일치와 수주 확인 후 예약한다", zero)
    plan = [{"title": "운송 / 검토 조건", "text": "익일 도착"}]
    assert _unsupported_history_claim("운송 실적이 있었다", plan)
    assert _unsupported_history_claim("Z-EX123의 운송 계획이었다", plan)
    assert not _unsupported_history_claim("익일 도착을 계획했다", plan)


def test_multi_clause_paraphrase_displays_support_for_both_claims():
    evidence = dict(HIT, text="조건부 일정을 검토했다. 최종 납기는 미정이다.")
    row = statement('precedent', '조건부 일정을 검토했다.')
    row['text'] = '일정은 조건부로 검토했고 최종 납기는 정해지지 않았다.'
    result = draft_reply(Model([row]), question=QUESTION, department='시험실', rfq_chunks=[], evidence=[evidence])
    assert result['statements'][0]['citations'][0]['quote'] == evidence['text']


@pytest.mark.parametrize(("claim", "quote"), [
    ("품번 Z-XP240을 적용한다.", "작업 라벨을 확인한다."),
    ("전개 x 24, 전개 y 38, 지름 φ8.5이다.", "외형은 종전대로 유지한다."),
])
def test_unsubstantiated_drawing_details_go_to_open_questions(claim, quote):
    source = {"chunk_id": "drawing", "text": quote}
    st = {"basis": "customer_requirement", "text": claim,
          "citations": [{"source_id": "drawing", "quote": quote}]}
    result = draft_reply(Model([st]), question=QUESTION, department="시험실", rfq_chunks=[source], evidence=[])
    assert not result["statements"]
    assert any("원문 근거" in question for question in result["open_questions"])
    source["text"] = quote + " " + claim
    result = draft_reply(Model([st]), question=QUESTION, department="시험실", rfq_chunks=[source], evidence=[])
    assert result["statements"][0]["text"] == claim
    assert claim in result["statements"][0]["citations"][0]["quote"]


def test_drawing_dimensions_cannot_change_axes_or_diameter():
    quote = "전개 x/y: 24 / 38 · φ8.5"
    source = {"chunk_id": "drawing", "text": quote}
    st = {"basis": "customer_requirement", "text": "전개 x 38, 전개 y 24, φ8.5",
          "citations": [{"source_id": "drawing", "quote": quote}]}
    result = draft_reply(Model([st]), question=QUESTION, department="시험실", rfq_chunks=[source], evidence=[])
    assert not result["statements"]
    st["text"] = "전개 x 24, 전개 y 38, 지름 8.5"
    result = draft_reply(Model([st]), question=QUESTION, department="시험실", rfq_chunks=[source], evidence=[])
    assert result["statements"][0]["text"] == st["text"]


@pytest.mark.parametrize(("claim", "kept"), [
    ("H1의 x 30, y 40, 지름 8입니다.", False),
    ("H1은 x 15, y 20, 지름 8입니다.", False),
    ("H1과 H2의 지름은 8입니다.", False),
    ("지름이 8인 특성은 H1입니다.", False),
    ("H3은 x 15, y 20, 지름 6.5입니다.", False),
    ("H1의 x 15, y 20, 지름은 6.5입니다.", True),
    ("H1의 지름은 6.5이고 H2의 지름은 8입니다.", True),
])
def test_dimensions_must_belong_to_the_cited_feature(claim, kept):
    passage = "특성: H1 · x mm: 15 · y mm: 20 · φ6.5. H2: x/y: 30/40, φ8."
    row = {"basis": "customer_requirement", "text": claim,
           "citations": [{"source_id": "drawing", "quote": "φ6.5"}]}
    result = draft_reply(Model([row]), question=QUESTION, department="시험실",
                         rfq_chunks=[{"chunk_id": "drawing", "text": passage}], evidence=[])
    if kept:
        assert result["statements"][0]["citations"][0]["quote"] == passage
    else:
        assert not result["statements"]
        assert any("원문 근거" in question for question in result["open_questions"])


def test_harness_edge_radius_follows_document_roles_and_cited_dimensions():
    missing = "대상 모서리 번호는 미지정."
    radius = "바닥 자유단 두 모서리와 플랜지 자유단 두 모서리 R3±0.25."
    sources = [{"chunk_id": "spec", "filename": "고객사양-개정2.md", "text": missing},
               {"chunk_id": "drawing", "is_drawing": True, "filename": "도면-개정2.md", "text": radius}]
    row = {"basis": "customer_requirement", "text": "스케치에는 R3±0.25가 표기되어 있다.",
           "citations": [{"source_id": "drawing", "quote": radius}]}
    gap = "R3±0.25가 적용되는 모서리 외에 추가 모서리가 있습니까?"
    result = draft_reply(Model([row], [gap]), question={**QUESTION, "question": "하네스 접촉부의 모서리는?"},
                         department="시험실", rfq_chunks=sources, evidence=[])
    assert result["statements"][0]["text"] == f"도면에 지정된 치수: {radius}"
    assert result["open_questions"] == [
        "도면의 자유단 네 모서리가 하네스 접촉부에 해당합니까? 해당한다면 R3±0.25도 적용합니까?"]


@pytest.mark.parametrize("text,quote,kept", [
    ("두 부서가 공동 확인해야 합니다.", "기술은 기술팀, 비용은 구매팀 창구입니다.", False),
    ("두 부서가 공동 확인해야 합니다.", "두 부서가 공동 확인해야 합니다.", True),
    ("과거 PRG-Z-2 적용 실적입니다.", "당시 주문량은 50개입니다.", False),
    ("과거 PRG-Z-2 적용 실적입니다.", "당시 PRG-Z-2 적용 실적입니다.", True),
])
def test_draft_requires_direct_evidence_for_roles_and_identifiers(text, quote, kept):
    row = statement("precedent", quote)
    row["text"] = text
    answer = draft_reply(Model([row]), question=QUESTION, department="시험실",
                         rfq_chunks=[], evidence=[{**HIT, "text": quote}])
    assert bool(answer["statements"]) is kept


def test_distinguishes_issued_document_from_approval():
    quote = "문서상태: 발행 / 승인효력 없음"
    row = {"basis": "customer_requirement", "text": "문서상태가 발행이나 승인효력이 없는 검토기록입니다.",
           "citations": [{"source_id": "r", "quote": quote}]}
    answer = draft_reply(Model([row]), question=QUESTION, department="시험실",
                         rfq_chunks=[{"chunk_id": "r", "text": quote}], evidence=[])
    assert "문서상태는 발행이며 승인 효력이 없는" in answer["statements"][0]["text"]


@pytest.mark.parametrize("claim,quote,keep", [
    ("검증 완료본을 제출해야 합니다.", "검증 계획만 제출해 주세요.", False),
    ("완성본을 제출할 필요 없습니다.", "계획만 요청하며 완성본을 제출할 필요 없습니다.", True),
    ("검증 완료본을 제출해야 합니다.", "검증 완료본을 제출해 주세요.", True),
    ("일괄 보류합니다.", "버전 불일치 시 제출 보류", False),
    ("버전 불일치 시 보류합니다.", "버전 불일치 시 제출 보류", True),
    ("문서상태는 검토기록입니다.", "문서상태: 발행 / 승인효력 없음", False),
    ("문서상태는 발행입니다.", "문서상태: 발행 / 승인효력 없음", True),
    ("가격 유효기간과 지급조건은 미확정입니다.", "양산 납기는 미확정입니다.", False),
    ("가격 유효기간은 별도 확인입니다.", "가격 유효기간은 별도 확인. 납기 미정.", True),
])
def test_draft_keeps_scope_of_the_quoted_source(claim, quote, keep):
    row = {"basis": "customer_requirement", "text": claim, "citations": [{"source_id": "s", "quote": quote}]}
    result = draft_reply(Model([row]), question=QUESTION, department="시험실",
                         rfq_chunks=[{"chunk_id": "s", "text": quote}], evidence=[])
    assert bool(result["statements"]) == keep
    if not keep:
        assert result["open_questions"]


@pytest.mark.parametrize(("claim", "quote", "flagged"), [
    ("가격유효기간·지급조건을 각각 표시해야 합니다.", "조건부 견적은 가격과 범위를 구분한다.", True),
    ("가격 유효기간과 지급조건을 표시한다.", "견적 유효기간을 표시한다.", True),
    ("가격 유효기간과 지급조건을 표시한다.", "유효기간과 결제조건을 표시한다.", False),
    ("희망 납품일의 구체 일자가 제시되지 않았다.", "초도 도착 희망일 2027-01-12", True),
    ("희망 납품일이 명시되지 않았습니다.", "시제품 도착 희망일 2027-01-12", True),
    ("납기일이 미기재 상태입니다.", "납기일이 미기재 상태입니다.", False),
    ("납품일의 선행조건이 명시되지 않았습니다.", "납기 7월", False),
    ("도착일과 그에 필요한 선행조건이 고객 요청에 명시되지 않았다.", "Z-91 도착 희망일 3월 8일", True),
    ("납기 및 전제 조건은 원문에 미기재", "B-22 희망 납기 8월 9일", True),
    ("납기는 8월 9일이고 선행조건은 원문에 미기재", "B-22 희망 납기 8월 9일", False),
    ("희망 납품일은 제안 일정이다.", "도착 희망일 2027-01-12", False),
])
def test_scope_of_delivery_and_commercial_fields(claim, quote, flagged):
    from optidocu.a_pipeline.a4 import _scope_gap
    assert bool(_scope_gap(claim, quote)) == flagged


@pytest.mark.parametrize(("quote", "claim", "kept"), [
    ("재질 문의 창구는 X-ENG다.", "이 요청은 시험실이 검토할 항목으로 지정되어 있습니다.", False),
    ("문의처는 X-ENG다. 시험실이 검토할 항목으로 지정되지 않았다.",
     "시험실이 검토할 항목으로 지정되어 있습니다.", False),
    ("문의처는 X-ENG다.", "시험실이 검토할 항목으로 지정되지 않았다.", True),
    ("재질 문의처는 시험실이다.", "시험실이 담당합니다.", False),
    ("재질 문의 창구는 X-ENG다.", "재질 문의 창구는 X-ENG다.", True),
    ("문의처는 X-ENG다. 시험실이 주관한다.", "시험실이 주관합니다.", True),
])
def test_contact_is_not_internal_assignment(quote, claim, kept):
    stmt = dict(basis="customer_requirement", text=claim,
                citations=[dict(source_id="line", quote=quote)])
    result = draft_reply(Model([stmt]), question=QUESTION, department="시험실",
                         rfq_chunks=[dict(chunk_id="line", text=quote)], evidence=[])
    assert bool(result["statements"]) == kept
    if not kept:
        assert any("내부 검토 담당" in q for q in result["open_questions"])


@pytest.mark.parametrize("quote,expected", [
    ("외형을 검사합니다.", "해당 항목은 외형을 검사합니다."),
    ("고객 요구 R040은 외형을 검사합니다.", "고객 요구 R040은 외형을 검사합니다."),
    ("부품 ABC-R040의 외형을 검사합니다.", "해당 항목은 외형을 검사합니다."),
])
def test_customer_draft_grounds_tracking_number_in_current_quote(quote, expected):
    row = {"basis": "customer_requirement", "text": "고객 요구 R040은 외형을 검사합니다.",
           "citations": [{"source_id": "drawing", "quote": quote}]}
    result = draft_reply(Model([row]), question=dict(QUESTION, requirement_id="R040"),
                         department="시험실", rfq_chunks=[{"chunk_id": "drawing", "text": quote}], evidence=[])
    assert result["requirement_id"] == "R040"
    assert result["statements"][0]["text"] == expected
    assert expected in result["draft_text"]
    assert result["statements"][0]["citations"] == row["citations"]


# D01 Q030: B120-A.md L29 and requirements-schedule.md L17.
_Q030_DRAWING = '특성: H4 · 전개 x: 50 · 전개 y: 90 · 형식·공칭mm: φ6.5'
_Q030_INSPECTION = '요구번호: R02 · 분야: 표면·검사 · 요구: FS-OIL-R1 방청유·VCI, 무도금. 기존 외형·홀·슬롯·평탄도·모서리 검사 유지; 새 시험/특수특성 지정 없음'
_Q030_LINK = '해당 요구는 표면·검사 분야에서 기존 외형·홀·슬롯·평탄도·모서리 검사를 유지하고 새 시험/특수특성은 지정하지 않는 조건과 함께 제시되어 있다.'


def _q030_draft(inspection_text, inspection_quote):
    sources = [{"chunk_id": "drawing", "text": _Q030_DRAWING},
               {"chunk_id": "inspection", "text": inspection_quote}]
    statements = [
        {"basis": "customer_requirement", "text": text,
         "citations": [{"source_id": source["chunk_id"], "quote": source["text"]}]}
        for text, source in zip((_Q030_DRAWING, inspection_text), sources)
    ]
    return draft_reply(Model(statements), question=dict(QUESTION, question=_Q030_DRAWING),
                       department="시험실", rfq_chunks=sources, evidence=[])


@pytest.mark.parametrize("quote", [_Q030_INSPECTION, "H4에는 R02 검사 조건을 적용한다."])
def test_d01_q030_preserves_independent_or_explicitly_linked_conditions(quote):
    result = _q030_draft(quote, quote)
    assert [(row["text"], row["citations"][0]["quote"]) for row in result["statements"]] == [
        (_Q030_DRAWING, _Q030_DRAWING), (quote, quote)]


@pytest.mark.parametrize("claim", [_Q030_LINK, "동일 요구번호 R02에서는 새 시험 지정이 없습니다.",
                                   "H4에도 R02 검사 조건을 적용합니다."])
def test_d01_q030_does_not_imply_general_inspection_is_specific_to_drawing_feature(claim):
    result = _q030_draft(claim, _Q030_INSPECTION)
    assert claim not in result["draft_text"]
    assert [row["text"] for row in result["statements"]] == [_Q030_DRAWING, _Q030_INSPECTION]
    assert [row["citations"][0]["source_id"] for row in result["statements"]] == ["drawing", "inspection"]
    assert any("H4" in gap and "적용" in gap for gap in result["open_questions"])


def test_explicit_feature_application_can_be_paraphrased():
    claim = "H4에는 R02 검사 조건을 적용합니다."
    result = _q030_draft(claim, "H4에는 R02 검사 조건을 적용한다.")
    assert result["statements"][1]["text"] == claim


@pytest.mark.parametrize("number", ["R02", "R137"])
@pytest.mark.parametrize("prefix", ["해당 요구번호", "요구번호"])
def test_requirement_number_names_its_cited_table(number, prefix):
    quote = _Q030_INSPECTION.replace("R02", number)
    result = _q030_draft(f"{prefix} {number}는 기존 검사를 유지합니다.", quote)
    drawing, inspection = result["statements"]
    assert drawing["text"] == _Q030_DRAWING
    assert inspection["text"] == f"요구표의 요구번호 {number}는 기존 검사를 유지합니다."
    assert inspection["citations"] == [{"source_id": "inspection", "quote": quote}]


@pytest.mark.parametrize("reviewers", [("자재팀", "설계팀"), ("공정", "검사실")])
def test_internal_reviewers_are_not_customer_instructions(reviewers):
    lead, support = reviewers
    question = dict(QUESTION, primary_department=lead, support_departments=[support])
    quote = "포장: 밀봉 상태 유지"
    claim = f"밀봉 상태는 {lead}과 {support}이 검토할 항목으로 제시되어 있다."
    def row(text):
        return dict(basis="customer_requirement", text=text, citations=[dict(source_id="spec", quote=quote)])
    for rows in ([row(claim)], [row(claim), row(quote)]):
        result = draft_reply(Model(rows), question=question, department=lead,
                             rfq_chunks=[dict(chunk_id="spec", text=quote)], evidence=[])
        assert [s["text"] for s in result["statements"]] == [quote]
        assert any("내부 검토 담당" in gap for gap in result["open_questions"])


@pytest.mark.parametrize("quote,expected", [
    ("시험실과 개발이 검토할 항목은 밀봉 상태다.", "시험실과 개발이 검토할 항목은 밀봉 상태다."),
    ("시험실이 검토할 항목은 밀봉 상태다. 개발은 문의 창구다.", "시험실이 검토할 항목은 밀봉 상태다. 개발은 문의 창구다."),
])
def test_customer_review_assignment_keeps_only_roles_named_in_source(quote, expected):
    row = dict(basis="customer_requirement", text="밀봉 상태는 시험실과 개발이 검토할 항목입니다.",
               citations=[dict(source_id="spec", quote=quote)])
    result = draft_reply(Model([row]), question=QUESTION, department="개발",
                         rfq_chunks=[dict(chunk_id="spec", text=quote)], evidence=[])
    assert [s["text"] for s in result["statements"]] == [expected]


@pytest.mark.parametrize("claim,quote,keep", [
    ("요구표의 요구번호 R842는 샘플 일정을 제시한다.", "샘플 도착 희망일은 10월 9일이다.", False),
    ("요구번호 REQ-36에 따르면 기한은 금요일이다.", "검토 기한은 금요일이다.", False),
    ("출하 조건은 요구번호 R1에 해당한다.", "수량조건: QTY-37 · 요청값: 120개 × 3회 · 확약 아님", False),
    ("요구사항 번호 R84에 따르면 검사가 필요하다.", "부품: PT-R84 · 요구번호: R842 · 검사 필요", False),
    ("요구표의 요구번호 R842는 샘플 일정을 제시한다.", "요구번호: R842 · 요구: 샘플 일정 제시", True),
])
def test_number_introduction_uses_its_own_displayed_citation(claim, quote, keep):
    citation = {"source_id": "row", "quote": quote}
    model = Model([{"basis": "customer_requirement", "text": claim, "citations": [citation]}])
    result = draft_reply(model, question=QUESTION, department="시험실", rfq_chunks=[
        {"chunk_id": "row", "text": quote}, {"chunk_id": "other", "text": claim},
    ], evidence=[])
    expected = claim if keep else quote
    assert result["statements"] == [{"basis": "customer_requirement", "text": expected, "citations": [citation]}]
    assert expected in result["draft_text"]


@pytest.mark.parametrize("label", ["요구ID", "항목 번호", "요구사항 번호"])
def test_requirement_label_variants_use_complete_identifier(label):
    from optidocu.a_pipeline.a4 import _attribute_requirement_number, _unsupported_requirement_number

    text = f"{label} QA-77/B는 검사를 요구한다."
    assert _unsupported_requirement_number(text, ["부품: XY-QA-77/B · 검사 실시", "항목 번호 QA-77/B2"])
    quotes = [f"{label}: QA-77/B · 요구: 검사 실시"]
    assert not _unsupported_requirement_number(text, quotes)
    assert _attribute_requirement_number(text, quotes).startswith("요구표의 요구번호 QA-77/B")


@pytest.mark.parametrize("explicit", [False, True])
def test_only_customer_can_request_feasibility_review(explicit):
    quote = "작업일자를 양식에 기재하십시오."
    if explicit:
        quote += " 기재 가능 여부를 검토해 회신하십시오."
    claim = "고객이 기재 가능 여부를 검토해 달라고 요청했습니다."
    stmt = dict(basis="customer_requirement", text=claim, citations=[dict(source_id="form", quote=quote)])
    result = draft_reply(Model([stmt]), question=QUESTION, department="시험실",
                         rfq_chunks=[dict(chunk_id="form", text=quote)], evidence=[])
    assert result["statements"][0]["text"] == (claim if explicit else quote)


def test_open_question_preserves_only_source_attributed_numbers():
    question = dict(QUESTION, review_points=[{"source_requirement_ids": ["R701", "R801"]}])
    result = draft_reply(Model([], ["R701·R801 연계 여부를 확인하십시오."]), question=question,
                         department="시험실", rfq_chunks=[dict(chunk_id="form", text="고객 항목 R701")], evidence=[])
    assert "R701" in result["open_questions"][0] and "R801" not in result["open_questions"][0]


@pytest.mark.parametrize("texts, expected", [
    (["고객은 점검표에 작업일자와 검사자를 기록하도록 요구합니다.", "작업일자와 검사자를 점검표에 기록하십시오."], ["작업일자와 검사자를 점검표에 기록하십시오."]),
    (["고객은 점검표에 작업일자를 기록하도록 요구합니다."], ["작업일자와 검사자를 점검표에 기록하십시오."]),
    (["점검표에 기록할 항목은 작업일자와 검사자입니다."], ["작업일자와 검사자를 점검표에 기록하십시오."]),
])
def test_cited_recording_instruction(texts, expected):
    quote = "작업일자와 검사자를 점검표에 기록하십시오."
    rows = [dict(basis="customer_requirement", text=text, citations=[dict(source_id="s", quote=quote)]) for text in texts]
    result = draft_reply(Model(rows), question=QUESTION, department="시험실",
                         rfq_chunks=[dict(chunk_id="s", text=quote)], evidence=[])
    assert [s["text"] for s in result["statements"]] == expected
    assert all(s["citations"] == rows[0]["citations"] for s in result["statements"])


@pytest.mark.parametrize("ending", ["요구하고 있습니다", "요구했습니다"])
def test_restated_instruction_and_internal_review_fallback_share_one_row(ending):
    quote = "작업일자와 검사자를 점검표에 기록하십시오."
    cite = dict(source_id="s", quote=quote)
    texts = [f"고객은 점검표에 작업일자와 검사자를 기록하도록 {ending}.",
             "해당 조건의 충족 여부를 검토하라는 요청입니다."]
    rows = [dict(basis="customer_requirement", text=text, citations=[cite]) for text in texts]
    result = draft_reply(Model(rows), question=QUESTION, department="시험실",
                         rfq_chunks=[dict(chunk_id="s", text=quote)], evidence=[])
    assert [s["text"] for s in result["statements"]] == [quote]


def test_extra_sample_allocation_requires_the_assigned_source():
    text = "비납품 7개를 납품량 외 추가한다."
    query = dict(QUESTION, review_points=[{"requirement_id": "R1", "text": text}],
                 requirement_citations={"R1": [{"chunk_id": "spec", "quote": text}]})
    result = draft_reply(Model([], ["시편 준비 방법을 확인해 주세요."]), question=query, department="시험실",
                         rfq_chunks=[dict(chunk_id="other", text=text), dict(chunk_id="spec", text=text)], evidence=[])
    assert result["statements"] == [{"basis": "customer_requirement", "text": text,
                                      "citations": [{"source_id": "spec", "quote": text}]}]


def test_question_retains_request_without_an_unverified_document_wide_claim():
    question = "사용 도면의 적용 범위를 확인해 주세요. 이번 RFQ 원문에는 품번이 명시되어 있지 않습니다."
    result = draft_reply(Model([], [question]), question=QUESTION, department="시험실", rfq_chunks=[], evidence=[])
    assert "사용 도면의 적용 범위를 확인해 주세요." in result["open_questions"]
    assert "명시되어 있지" not in result["draft_text"]
