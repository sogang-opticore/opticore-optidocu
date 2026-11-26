import pytest

from optidocu.a_pipeline.a3 import confirm, propose
from optidocu.a_pipeline.a4 import draft_reply
from optidocu.a_pipeline.contacts import draft_contact_context, link_inquiry_contacts


SPEC = "REQ-C-2025-9004-SPEC.md"
DRAWING = "DWG-C-HB310.md"
REQUEST = "하네스 접촉부 날카로운 모서리 없음"
MISSING = "대상 모서리 번호, 허용 수치, 한도견본은 첨부하지 않았다."
RADIUS = "바닥 자유단 두 모서리와 플랜지 자유단 두 모서리 R2±0.5."
CONTACT = "접촉부 관련 적용방법은 C-ENG·C-QUA로 질의한다."
SOURCES = [
    {"chunk_id": "spec", "filename": SPEC, "text": REQUEST + ". " + MISSING},
    {"chunk_id": "radius", "filename": DRAWING, "is_drawing": True, "text": RADIUS},
    {"chunk_id": "contacts", "filename": DRAWING, "is_drawing": True, "origins": [{"lines": "L18"}],
     "text": "별첨 조립위치 스케치와 함께 하네스 접촉부에 날카로운 모서리가 없어야 한다. " + CONTACT},
]


def demand(rid, text, filename):
    return {"requirement_id": rid, "text": text, "citations": [{"filename": filename, "quote": text}]}


ROWS = [demand("R025", REQUEST, SPEC), demand("R026", MISSING, SPEC), demand("R045", RADIUS, DRAWING)]


class Model:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.inputs = {}

    def complete(self, stage, prompt, payload, schema):
        self.inputs[stage] = payload
        return schema.model_validate(next(self.responses))


def test_contacts_are_sourced_and_do_not_assign_a_department():
    contacts = link_inquiry_contacts(ROWS, SOURCES)
    assert set(contacts) == {"R025"}
    assert link_inquiry_contacts(ROWS, SOURCES[:2]) == {}
    assert link_inquiry_contacts(ROWS, [{**SOURCES[2], "is_drawing": False}]) == {}
    point = {"requirement_id": "R025", "kind": "customer", "text": REQUEST,
             "reason": "고객 요구", "source_requirement_ids": ["R025"]}
    model = Model([{"questions": [{"requirement_id": "R025", "question": REQUEST, "review_points": [point]}]},
                   {"primary_department": None, "support_departments": [], "rationale": "이력 없음",
                    "evidence_ids": []}, {"statements": [], "open_questions": ["고객에 확인"]}])
    proposed = propose(model, ROWS[:1], ["사내검토팀"], lambda q: [], inquiry_contacts=contacts)
    assert proposed[0]["primary_department"] is None and proposed[0]["support_departments"] == []
    confirmed, = confirm(proposed, [{"question_id": "Q001", "primary_department": "사내검토팀"}],
                         ["사내검토팀"], "담당자")
    contact, = confirmed["review_points"][0]["customer_inquiry_contacts"]
    assert contact == {"departments": ["C-ENG", "C-QUA"], "quote": CONTACT,
                       "chunk_id": "contacts", "filename": DRAWING, "origins": [{"lines": "L18"}]}
    # The same context can be restored for an assignment saved before contacts were added.
    points, chunks = draft_contact_context([point], ROWS, SOURCES, {"spec"})
    assert points[0]["customer_inquiry_contacts"] == [contact]
    draft_reply(model, question={**confirmed, "review_points": points}, department="사내검토팀",
                rfq_chunks=chunks, evidence=[])
    payload = model.inputs["A4.draft"]
    assert payload["review_points"] == points
    assert [(s["source_id"], s["text"]) for s in payload["sources"]] == [
        ("spec", SOURCES[0]["text"]), ("contacts", CONTACT)]
    other = [{"requirement_id": "R045"}]
    assert draft_contact_context(other, ROWS, SOURCES, {"radius"}) == (other, [SOURCES[1]])


GOOD_QUESTION = "도면의 자유단 네 모서리가 하네스 접촉부에 해당합니까? 해당한다면 R2±0.5도 적용합니까?"
ASSUMED_OVERLAP = "R2±0.5가 적용되는 4개 모서리 외에 추가로 무디게 처리해야 하는 모서리 번호가 있는지 확인 필요"
WRONG_SOURCE = "조립위치 스케치에는 바닥 자유단 두 모서리와 플랜지 자유단 두 모서리에 R2±0.5가 표기되어 있다."


@pytest.mark.parametrize("source_text,question", [
    ("도면에 지정된 치수: " + RADIUS, GOOD_QUESTION),
    pytest.param("도면에 지정된 치수: " + RADIUS, ASSUMED_OVERLAP,
                 marks=pytest.mark.xfail(strict=True, reason="D08: 포함 관계를 전제한 질문이 초안에 남음")),
    pytest.param(WRONG_SOURCE, GOOD_QUESTION,
                 marks=pytest.mark.xfail(strict=True, reason="D08: 도면 치수를 별첨 스케치에 귀속한 문장이 남음")),
])
def test_d08_draft_preserves_radius_scope_and_document(source_text, question):
    model = Model([{"statements": [
        {"basis": "customer_requirement", "text": source_text,
         "citations": [{"source_id": "radius", "quote": RADIUS}]},
        {"basis": "customer_requirement", "text": MISSING,
         "citations": [{"source_id": "spec", "quote": MISSING}]},
    ], "open_questions": [question]}])
    result = draft_reply(model, question={"status": "confirmed", "question_id": "Q1", "requirement_id": "R025",
                                          "question": REQUEST, "primary_department": "사내검토팀"},
                         department="사내검토팀", rfq_chunks=SOURCES[:2], evidence=[])
    assert MISSING in result["draft_text"]
    assert WRONG_SOURCE not in result["draft_text"]
    assert ASSUMED_OVERLAP not in result["draft_text"]
    if question == GOOD_QUESTION and source_text != WRONG_SOURCE:
        assert GOOD_QUESTION in result["open_questions"] and RADIUS in result["draft_text"]
