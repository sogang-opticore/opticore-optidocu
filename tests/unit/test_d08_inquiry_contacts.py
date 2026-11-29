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


def test_inquiry_contacts_follow_cited_parts_after_renaming_and_keep_separate_directives():
    spec, drawing = "신규 요청.pdf", "assembly-r3.svg"
    first = "센서 접촉부 관련 처리방법은 VENDOR-QA 및 개발팀에 문의한다."
    second = "도금 두께는 SUP-ENG로 질의한다."
    rows = [demand("S", "센서 접촉부의 처리 방법", spec),
            demand("C", "케이블 접촉부의 처리 방법", spec),
            demand("P", "도금 두께를 확인", spec)]
    sources = [{"chunk_id": "spec", "filename": spec, "text": ". ".join(r["text"] for r in rows)},
               {"chunk_id": "dwg", "filename": drawing, "is_drawing": True, "text": first + " " + second}]
    unsupported = {**rows[0], "requirement_id": "U", "citations": rows[1]["citations"]}
    absent = demand("M", "센서 접촉부는 별도 도장한다", spec)
    contacts = link_inquiry_contacts([*rows, unsupported, absent], sources)
    assert set(contacts) == {"S", "P"}
    assert [(c["quote"], c["departments"]) for c in contacts["S"]] == [(first, ["VENDOR-QA", "개발팀"])]
    assert [(c["quote"], c["departments"]) for c in contacts["P"]] == [(second, ["SUP-ENG"])]
    assert contacts["S"][0]["filename"] == drawing
    _, chunks = draft_contact_context([{"requirement_id": "S"}, {"requirement_id": "P"}],
                                     rows, sources, {"spec"})
    assert chunks == sources


def test_abbreviated_subject_is_scoped_to_its_part_and_negation_is_not_an_instruction():
    row = demand("other", "전극 접촉부 날카로운 모서리 없음", SPEC)
    spec = {**SOURCES[0], "text": SOURCES[0]["text"] + ". " + row["text"]}
    drawing = {**SOURCES[2], "filename": "renamed drawing.md",
               "text": SOURCES[2]["text"] + " 전극 접촉부 관련 처리는 B-QA에 문의하지 않는다."}
    assert set(link_inquiry_contacts([*ROWS, row], [spec, drawing])) == {"R025"}


GOOD_QUESTION = "도면의 자유단 네 모서리가 하네스 접촉부에 해당합니까? 해당한다면 R2±0.5도 적용합니까?"
ASSUMED_OVERLAP = "R2±0.5가 적용되는 4개 모서리 외에 추가로 무디게 처리해야 하는 모서리 번호가 있는지 확인 필요"
WRONG_SOURCE = "조립위치 스케치에는 바닥 자유단 두 모서리와 플랜지 자유단 두 모서리에 R2±0.5가 표기되어 있다."


@pytest.mark.parametrize("source_text,question", [
    ("도면에 지정된 치수: " + RADIUS, GOOD_QUESTION),
    ("도면에 지정된 치수: " + RADIUS, ASSUMED_OVERLAP),
    (WRONG_SOURCE, GOOD_QUESTION),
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
    if question == ASSUMED_OVERLAP:
        assert any(RADIUS in q and "검토 대상과 일치" in q and "R2±0.5도 적용" in q
                   for q in result["open_questions"])
    else:
        assert GOOD_QUESTION in result["open_questions"]
    assert result["statements"][0]["text"] == "도면에 지정된 치수: " + RADIUS
    assert result["statements"][0]["citations"] == [{"source_id": "radius", "quote": RADIUS}]


def test_contacts_follow_cited_subject_and_explicit_instruction():
    directive = "실링부 문의는 기구팀·검사팀에 문의하십시오."
    source = dict(chunk_id="d", filename="renamed.svg", is_drawing=True, text=directive)

    def requirement(subject):
        return dict(requirement_id=subject, text=subject, citations=[dict(quote=subject)])

    rows = [requirement("실링부"), requirement("고정부")]
    linked = link_inquiry_contacts(rows, [source])
    assert list(linked) == ["실링부"]
    assert linked["실링부"][0]["departments"] == ["기구팀", "검사팀"]
    assert linked["실링부"][0]["quote"] == directive
    assert not link_inquiry_contacts([requirement("실링부 검사는 별도 요구 A7을 함께 검토한다.")], [source])
    assert not link_inquiry_contacts(rows, [dict(source, text="실링부 검사에는 기구팀·검사팀이 참여한다.")])
    assert not link_inquiry_contacts([dict(rows[0], citations=[dict(quote="고정부")])], [source])


@pytest.mark.parametrize("quote,correct_gap", [("좌측 모서리 R3±0.2", True), ("실링부 모서리 R3±0.2", False)])
def test_radius_uses_cited_feature_and_actual_dimension(quote, correct_gap):
    from optidocu.a_pipeline.a4 import _review_drawing_radius

    chunks = [dict(chunk_id="d", is_drawing=True, filename="new.svg", text=quote),
              dict(chunk_id="s", filename="request.txt", text="실링부 모서리 검토. 대상은 미지정.")]
    rows = [dict(basis="customer_requirement", text="스케치에는 R3±0.2가 명시되어 있다.",
                 citations=[dict(source_id="d", quote=quote)])]
    original = "R3±0.2가 적용되는 모서리 외에 추가 대상은?"
    gaps = [original]
    _review_drawing_radius("실링부 모서리 검토", chunks, rows, gaps)
    assert rows[0]["text"] == "도면에 지정된 치수: " + quote
    assert (gaps[0] != original) == correct_gap
    rows[0]["text"] = "스케치에는 R3±0.2가 명시되어 있다."
    _review_drawing_radius("실링부 모서리 검토", [dict(chunks[0], is_drawing=False)], rows, [original])
    assert rows[0]["text"].startswith("스케치")
