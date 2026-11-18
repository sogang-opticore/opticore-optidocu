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
questions = {"questions": [{"requirement_id": "B7", "question": "7월 케이블 회수 검사 적용 여부?"}]}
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
    assert proposed[0]["status"] == "proposed"
    approved = confirm(proposed, [{"question_id": "Q001", "question": "회수 기준을 누가 보유하는가?",
                                   "primary_department": "운영처", "support_departments": []}], departments, "담당자")
    assert (approved[0]["confirmed_by"], approved[0]["primary_department"]) == ("담당자", "운영처")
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
