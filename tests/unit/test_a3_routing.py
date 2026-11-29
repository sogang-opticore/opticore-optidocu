import pytest

from optidocu.a_pipeline.a3 import confirm, propose
from optidocu.a_pipeline.provider import ModelError


class Scripted:
    def __init__(self, decisions):
        self.decisions = iter(decisions)
        self.calls = []

    def complete(self, stage, instruction, payload, schema):
        self.calls.append((stage, payload))
        return schema.model_validate(next(self.decisions))


requirements = [{"requirement_id": "B7", "text": "케이블은 7월부터 회수 검사를 수행해야 한다."}]
departments = ["회수담당", "정비소", "운영처"]
def point(rid, kind, text, reason="분류 근거", sources=()):
    return {"requirement_id": rid, "kind": kind, "text": text, "reason": reason,
            "source_requirement_ids": list(sources)}


questions = {"questions": [{"requirement_id": "B7", "question": "7월 케이블 회수 검사 적용 여부?",
                             "review_points": [point("B7", "customer", "회수 검사 적용 여부")]}]}
history = [{"case_id": "c1", "evidence_id": "e1", "text": "정비소와 회수담당 공동회신"},
           {"case_id": "c1", "evidence_id": "e1b", "text": "추가 단순 언급"},
           {"case_id": "c2", "evidence_id": "e2", "department": "운영처", "text": "회수담당 실측 검토"}]
suggestion = {"primary_department": "회수담당", "support_departments": ["정비소"], "rationale": "회수 검토 전례",
              "evidence_ids": ["e2", "e1"]}


def test_multiple_cases_per_question_and_explicit_confirmation():
    client = Scripted([questions, suggestion])
    queries = []
    def search(question):
        queries.append(question)
        return history
    proposed = propose(client, requirements, departments, search)
    assert queries == [proposed[0]["question"]]
    assert [h["case_id"] for h in client.calls[1][1]["historical_cases"]] == ["c1", "c2"]
    assert proposed[0]["evidence_ids"] == ["e2", "e1"]
    retrieved = {hit["evidence_id"]: hit["case_id"] for hit in proposed[0]["retrieved_cases"]}
    assert retrieved == {"e1": "c1", "e2": "c2"}
    assert [retrieved[key] for key in proposed[0]["evidence_ids"]] == proposed[0]["case_ids"] == ["c2", "c1"]
    assert proposed[0]["status"] == "proposed"
    approved = confirm(proposed, [{"question_id": "Q001", "question": "회수 기준을 누가 보유하는가?",
                                   "primary_department": "운영처", "support_departments": []}], departments, "담당자")
    assert (approved[0]["confirmed_by"], approved[0]["primary_department"]) == ("담당자", "운영처")
    assert approved[0]["evidence_ids"] == ["e2", "e1"] and approved[0]["case_ids"] == ["c2", "c1"]
    assert approved[0]["original_suggestion"]["primary_department"] == "회수담당"
    assert proposed[0]["status"] == "proposed"


def test_lack_of_history_abstains_until_person_supplies_lead():
    abstained = {"primary_department": None, "support_departments": [], "rationale": "지정 근거 없음", "evidence_ids": []}
    proposed = propose(Scripted([questions, abstained]), requirements, departments, lambda q: [])
    with pytest.raises(ValueError, match="주관 부서"):
        confirm(proposed, [{"question_id": "Q001"}], departments, "담당자")
    approved = confirm(proposed, [{"question_id": "Q001", "primary_department": "운영처"}], departments, "담당자")
    assert approved[0]["status"] == "confirmed"


@pytest.mark.parametrize("bad", [
    {**suggestion, "primary_department": "등록되지 않은 부서"},
    {**suggestion, "support_departments": ["회수담당"]},
    {**suggestion, "evidence_ids": ["다른-회사의-근거"]},
    {**suggestion, "evidence_ids": []},
])
def test_invalid_routing_output_is_rejected(bad):
    with pytest.raises(ModelError, match="검증 실패"):
        propose(Scripted([questions, bad, bad]), requirements, departments, lambda q: history)


def test_confirmation_cannot_use_unknown_dept_or_partially_cover_batch():
    proposed = propose(Scripted([questions, suggestion]), requirements, departments, lambda q: history)
    with pytest.raises(ValueError):
        confirm(proposed, [], departments, "담당자")
    with pytest.raises(ValueError):
        confirm(proposed, [{"question_id": "Q001", "primary_department": "타 기관"}], departments, "담당자")


def test_grouped_question_preserves_independent_customer_obligations_and_source_scope():
    rows = [*requirements, {"requirement_id": "B8", "text": "측정 기록 제출 여부", "response_required": True,
                             "source_requirement_ids": ["B8", "S9"]},
            {"requirement_id": "S9", "kind": "source_condition", "text": "교정 기준 개정본 적용"}]
    request = {"questions": [{"requirement_id": "B7", "question": "회수 검사와 기록을 누가 확인합니까?",
                              "review_points": [point("B7", "customer", "추가 납기 약속"),
                                                point("B8", "customer", "측정 기록 제출 여부"),
                                                point("B8", "prerequisite", "어떤 개정에 적용 가능한가?",
                                                      "개정별로 다른 기록을 제공하기 때문", ["S9"]),
                                                point("B7", "advisory", "사내 접수처는 어디인가?")]}]}
    distinct = {"comparisons": [
        {"check_id": key, "relation": "distinct", "customer_quote": "", "independent_fact": text}
        for key, text in [("1.3", "적용 가능한 개정"), ("1.4", "내부 접수처")]]}
    proposed = propose(Scripted([request, distinct, suggestion]), rows, departments, lambda _: history)
    points = proposed[0]["review_points"]
    assert [p["requirement_id"] for p in points] == ["B7", "B8", "B8", "B7"]
    assert points[0]["text"] == requirements[0]["text"]
    assert points[1]["source_requirement_ids"] == ["B8", "S9"] and points[0]["source_requirement_ids"] == ["B7"]
    approved, = confirm(proposed, [{"question_id": "Q001", "review_points": [
        {"point_id": points[0]["point_id"], "responsible_departments": ["회수담당"]},
        {"point_id": points[2]["point_id"], "kind": "advisory", "reason": "기준 개정은 달라도 기록 양식은 동일"}]}],
        departments, "조율자")
    assert approved["review_points"][0]["responsible_departments"] == ["회수담당"]
    assert approved["review_points"][1]["responsible_departments"] == ["회수담당", "정비소"]
    assert approved["review_points"][2]["kind"] == "advisory"
    assert proposed[0]["review_points"][2]["kind"] == "prerequisite"
    for patch in [{"kind": "advisory", "reason": "생략"}, {"text": "확인했다"}, {"responsible_departments": ["운영처"]}]:
        with pytest.raises(ValueError):
            confirm(proposed, [{"question_id": "Q001", "review_points": [{"point_id": points[0]["point_id"], **patch}]}],
                    departments, "주관")


@pytest.mark.parametrize("points", [
    [point("B7", "advisory", "내부 참고")],
    [point("B7", "customer", "중복"), point("B7", "customer", "중복")],
    [point("B7", "customer", "검토", sources=["OUTSIDE"])],
])
def test_invalid_model_links_fail_closed(points):
    bad = {"questions": [{"requirement_id": "B7", "question": "검토해 주세요.", "review_points": points}]}
    with pytest.raises(ModelError, match="연결 검증"):
        propose(Scripted([bad, bad]), requirements, departments, lambda _: [])


def test_old_confirmed_questions_resolve_against_original_requirement():
    from optidocu.a_pipeline.a3 import review_points_for

    saved = {"requirement_id": "B7", "question_id": "Q007", "question": "고객 요구 및 내부 사정은?",
             "primary_department": "회수담당", "support_departments": []}
    point_, = review_points_for(saved, requirements)
    assert (point_["point_id"], point_["text"], point_["kind"]) == ("Q007-P01", requirements[0]["text"], "customer")
    assert review_points_for(saved, [{**requirements[0], "kind": "drawing_identity"}]) == []


def test_conflict_counterpart_is_grounded_for_both_questions_but_not_for_independent_item():
    rows = [{"requirement_id": rid, "text": text, "source_requirement_ids": sources, "conflict_ids": conflicts,
             "response_required": rid != "S"}
            for rid, text, sources, conflicts in [("A", "상자 수량", ["A", "S"], []),
                                                  ("B", "13개 가능 여부", ["B"], ["D"]),
                                                  ("S", "적용 품번", ["S"], []),
                                                  ("D", "29개 가능 여부", ["D"], ["B"])]]
    qa = {"requirement_id": "A", "question": "상자 수량은?", "review_points": [point("A", "customer", "수량", sources=["S"])]}
    qb = {"requirement_id": "B", "question": "상충한 검사 요청을 확인해 주세요.",
          "review_points": [point("B", "customer", "13개", sources=["D"]), point("D", "customer", "29개")]}
    client = Scripted([{"questions": [qa, qb]}, suggestion, suggestion])
    packaging, inspection = propose(client, rows, departments, lambda _: history)
    assert packaging["review_points"][0]["source_requirement_ids"] == ["A", "S"]
    first, second = inspection["review_points"]
    assert first["source_requirement_ids"] == ["B", "D"]
    assert second["source_requirement_ids"] == ["D", "B"]  # Even when model omits the counterpart.
    payload = client.calls[0][1]
    assert [(r["requirement_id"], r["allowed_source_requirement_ids"]) for r in payload["requirements"]] == [
        ("A", ["A", "S"]), ("B", ["B", "D"]), ("D", ["D", "B"])]
    assert [r["requirement_id"] for r in payload["context"]] == ["S"]


def test_only_corroborated_internal_restatement_is_removed():
    text = "시설의 점검표를 전자문서로 제공할 수 있는지 회신해 주세요."
    rows = [{"requirement_id": "F", "text": text}]
    checks = [point("F", "customer", text),
              point("F", "prerequisite", "점검표 전자본의 제공 가능 여부를 확인했는가?"),
              point("F", "prerequisite", "이전 관리사 대신 당사가 점검표를 공개할 권리가 있는가?"),
              point("F", "prerequisite", "이 자료에 제삼자 동의 절차가 포함되는가?"),
              point("F", "advisory", "담당 시설과 협의가 필요한가?")]
    questions = {"questions": [{"requirement_id": "F", "question": "점검표를 제공할 수 있는가?", "review_points": checks}]}
    audit = {"comparisons": [
        {"check_id": "1.2", "relation": "restatement", "customer_quote": text, "independent_fact": ""},
        {"check_id": "1.3", "relation": "distinct", "customer_quote": "", "independent_fact": "자료 공개 권한"},
        {"check_id": "1.4", "relation": "uncertain", "customer_quote": "", "independent_fact": "동의 필요 여부 불명"},
        {"check_id": "1.5", "relation": "restatement", "customer_quote": "출처에 없는 문장", "independent_fact": ""}]}
    client = Scripted([questions, audit, suggestion])
    q, = propose(client, rows, departments, lambda _: history)
    assert [p["text"] for p in q["review_points"]] == [p["text"] for i, p in enumerate(checks) if i != 1]
    assert [stage for stage, _ in client.calls] == ["A3.questions", "A3.check_distinctness", "A3.route"]
    assert [p["point_id"] for p in q["review_points"]] == [f"Q001-P{i:02}" for i in range(1, 5)]


def test_abstention_cites_discussed_but_excluded_history():
    hits = [{"case_id": case, "evidence_id": key, "text": "검토 기록", "source": "review.md",
             "locator": "L31"} for case, key in [("H05", "a"), ("H03", "b"), ("H01", "c")]]
    abstain = {"primary_department": None, "support_departments": [],
               "rationale": "H05와 H03은 직접 근거가 부족하다. 품번 PRG-C-H01을 확인한다.",
               "evidence_ids": ["a"]}
    q, = propose(Scripted([questions, abstain]), requirements, departments, lambda _: hits)
    assert q["primary_department"] is None and q["support_departments"] == []
    assert q["evidence_ids"] == ["a", "b"] and q["case_ids"] == ["H05", "H03"]
    cited = {h["evidence_id"]: h for h in q["retrieved_cases"]}
    assert (cited["b"]["source"], cited["b"]["locator"]) == ("review.md", "L31")


def test_unmet_conditional_department_is_excluded_from_active_support(monkeypatch):
    from optidocu.a_pipeline import a3
    monkeypatch.setattr(a3, '_questions', lambda *_: [('R1', '외부 시험 필요 여부', [])])
    class ConditionalModel:
        def complete(self, stage, prompt, payload, schema):
            return schema(primary_department='분석', support_departments=['측정', '조달'],
                          conditional_support_departments=['조달'], evidence_ids=['rule'],
                          rationale='외부 수행 확정 시 조달 참여')
    rules = [{'evidence_id': 'rule', 'case_id': '', 'text': '외부 수행 시 조달'}]
    result, = a3.propose(ConditionalModel(), [], ['분석', '측정', '조달'], lambda _: [], routing_rules=rules)
    assert result['support_departments'] == ['측정']
    assert result['conditional_support_departments'] == ['조달']
def test_assigned_department_must_agree_with_explanation():
    bad = {**suggestion, "rationale": "이번 질문은 primary_department를 null로 두었다."}
    client = Scripted([questions, bad, suggestion])
    result, = propose(client, requirements, departments, lambda _: history)
    assert result["rationale"] == suggestion["rationale"]
    assert "validation_feedback" in client.calls[-1][1]


def test_persistent_assignment_contradiction_leaves_question_for_reviewer():
    bad = {**suggestion, "rationale": "primary_department를 null로 두었다."}
    row, = propose(Scripted([questions, bad, bad]), requirements, departments, lambda _: history)
    assert row["primary_department"] is None and row["support_departments"] == []
    assert "담당자가" in row["rationale"]


@pytest.mark.parametrize('quote, expected', [
    ('홀 중심 간격 25 mm를 확인한다.', False),
    ('홀 중심 간격 25 mm를 검사성적서에 기록한다.', True),
])
def test_report_recording_question_needs_evidence_on_its_drawing(quote, expected):
    row = dict(requirement_id='B7', kind='drawing_review', text=quote, citations=[{'quote': quote}])
    question = '홀 중심 간격을 검사성적서에 기재할 수 있습니까?'
    output = {'questions': [dict(questions['questions'][0], question=question)]}
    client = Scripted([output, suggestion])
    result, = propose(client, [row], departments, lambda _: history)
    assert (result['question'] == question) is expected
    assert '25 mm' in result['review_points'][0]['text']
    if not expected:
        assert '성적서' not in result['question'] and '25 mm' in result['question']
    assert client.calls[-1][1]['question'] == result['question']


def test_unassigned_current_conclusion_in_connective_form():
    bad = dict(suggestion, rationale='따라서 primary_department는 null로 두고, 회신 책임은 확인해야 한다.')
    row, = propose(Scripted([questions, bad, bad]), requirements, departments, lambda _: history)
    assert row['primary_department'] is None and row['support_departments'] == []


@pytest.mark.parametrize(("kind", "quote", "question"), [
    ("drawing_review", "구멍 지름 5 mm", "구멍 지름을 검사성적서에 반영할 수 있습니까?"),
    ("requirement", "시제품은 3월 2일 도착 희망", "도착 일정을 성적서에 기록할 수 있습니까?"),
])
def test_question_keeps_requested_scope_for_reports(kind, quote, question):
    row = dict(requirement_id="B7", kind=kind, text=quote, citations=[{"quote": quote}])
    output = {"questions": [dict(questions["questions"][0], question=question)]}
    result, = propose(Scripted([output, suggestion]), [row], departments, lambda _: history)
    assert quote in result["question"]
    assert "성적서" not in result["question"]


@pytest.mark.parametrize("department", ["정비소", "운영처"])
def test_repeated_support_conflict_holds_only_named_department(department):
    other = next(d for d in departments if d not in (department, "회수담당"))
    conflict = dict(suggestion, support_departments=[department, other],
                    rationale=f"{department}는 협조 후보에서 제외했다.")
    client = Scripted([questions, conflict, conflict])
    result, = propose(client, requirements, departments, lambda _: history)
    assert department in client.calls[-1][1]["validation_feedback"]
    assert result["primary_department"] == "회수담당"
    assert result["support_departments"] == [other]
    assert f"담당자 확인 필요 — {department} 협조 여부" in result["rationale"]


@pytest.mark.parametrize("text", ["과거 사례에서는 정비소를 협조 후보에서 제외했다.",
                                  "이번에는 정비소가 필요하나 과거 사례에서는 정비소를 협조 후보에서 제외했다.",
                                  "정비소를 협조 후보에서 제외했다는 뜻은 아니다.",
                                  "정비소를 이번 협조 후보로 제안한다. 과거 코드 대응은 미확인이다."])
def test_support_history_and_uncertainty_preserve_candidate(text):
    client = Scripted([questions, dict(suggestion, rationale=text)])
    result, = propose(client, requirements, departments, lambda _: history)
    assert result["support_departments"] == ["정비소"]
    assert result["rationale"] == text


def test_support_retry_can_retain_candidate_when_explanation_is_corrected():
    client = Scripted([questions, dict(suggestion, rationale="정비소는 협조 후보에 포함하지 않았다."), suggestion])
    result, = propose(client, requirements, departments, lambda _: history)
    assert result["support_departments"] == ["정비소"]
    assert result["rationale"] == suggestion["rationale"]


@pytest.mark.parametrize("case, department, passage, attribution", [
    ("CASE-72", "정비소", "정비소가 케이블 검사 조건을 회신했다.", "검토를 주관한 이력이 확인된다"),
    ("ABC7", "운영처", "운영처는 납기 문의에 회신했다. 정비소가 납기 검토를 주관했다.", "납기 검토를 주도했다"),
    ("CASE-18", "정비소", "검사 주관 부서: 정비소", "검사의 주관 부서였다"),
    ("REF-42", "운영처", "운영처는 검토 대상에서 제외됐다.", "검토 주관으로 지정됐다"),
])
def test_historical_lead_is_rendered_from_the_named_case(case, department, passage, attribution):
    current = "이번에는 회수담당을 주관 후보로 제안한다."
    hits = [dict(history[0], case_id=case, text=passage),
            dict(history[-1], text=f"{department}가 검토를 주관했다.")]
    rationale = f"{case}에서 {department}가 {attribution}. {current}"
    result, = propose(Scripted([questions, dict(suggestion, rationale=rationale)]),
                      requirements, departments, lambda _: hits)
    assert result["rationale"] == f"{case} 인용 원문: «{passage}» {current}"
    assert result["primary_department"] == suggestion["primary_department"]


def test_historical_uncertainty_and_current_assignment_are_preserved():
    rationale = "c1에서 주관한 이력이 확인되지 않았다. 이번 주관 후보는 회수담당이다."
    result, = propose(Scripted([questions, dict(suggestion, rationale=rationale)]),
                      requirements, departments, lambda _: history)
    assert result["rationale"] == rationale


def test_historical_lead_without_identified_case_requests_source():
    answer = dict(suggestion, rationale="당시 주관 부서는 운영처였다. 이번에는 회수담당을 제안한다.")
    result, = propose(Scripted([questions, answer]), requirements, departments, lambda _: history)
    assert "과거 주관 부서는 해당 사례의 배정 원문을 확인해야 합니다." in result["rationale"]
    assert "운영처였다" not in result["rationale"]
    assert "이번에는 회수담당을 제안한다." in result["rationale"]
