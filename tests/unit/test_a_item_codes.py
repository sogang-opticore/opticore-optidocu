"""RFQ item codes in search, and files carried inside a mail (2026-11-19 verification fixes)."""
import hashlib
import json
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from optidocu.a_pipeline import api
from optidocu.a_pipeline.retrieval import fusion, identifiers
from optidocu.backend.app import create_app
from optidocu.backend.config import Settings
from optidocu.ingestion.mail import attachments, render_mail


def test_identifiers_keep_item_codes_and_drop_dates_rows_forms_and_paths():
    text = ("대상: PRG-B-E1 / B-MP120 A · DWG-B-MP120/A 유지 · B-MP120 재견적. MS-CQ10-R1, REQ-B-2025-0021/01. "
            "2025-10-01T08:40 희망은10/20 L01/L02 B-03 company-a/records/technical/b120-a.md R01 deepseek-flash")
    codes = identifiers(text)
    assert codes[0] == "b-mp120"                                  # the most frequent code first
    assert {"prg-b-e1", "dwg-b-mp120/a", "dwg-b-mp120", "ms-cq10-r1", "req-b-2025-0021/01", "req-b-2025-0021"} <= set(codes)
    assert not {c for c in codes if c[0].isdigit() or "10/20" in c or c in {"l01/l02", "b-03", "r01", "deepseek-flash"}
                or c.count("/") > 1}
    assert identifiers("시편 7개를 측정 완료했습니다.") == []


def test_codes_lift_a_same_item_passage_without_changing_the_default_ranking():
    passages = ["포장 수량과 납기 일반 검토", "B-MP120 반복 견적의 포장 검토 기록", "DWG-B-MP120/A 도면의 치수 검토"]
    similarities = [0.9, 0.1, 0.2]
    question = "포장 수량과 납기를 검토해 주세요"
    assert fusion(question, passages, similarities) == fusion(question, passages, similarities, ())
    assert fusion(question, passages, similarities)[0] == 0
    lifted = fusion(question, passages, similarities, ["b-mp120"])
    assert lifted.index(1) < lifted.index(2) and 1 in lifted[:2]
    # B-MP120 matches inside DWG-B-MP120 but not inside B-MP1200
    assert fusion("x", ["B-MP1200", "DWG-B-MP120"], [0.5, 0.4], ["b-mp120"])[0] == 1


def test_forwarded_message_is_carried_as_an_eml_file():
    original = EmailMessage()
    original["Subject"] = "원래 요청"
    original.set_content("납기 조건: 11월 30일 도착")
    mail = EmailMessage()
    mail["Subject"] = "FW: 원래 요청"
    mail.set_content("아래 메일을 확인해 주세요.")
    mail.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf", filename="도면.pdf")
    mail.add_attachment(original)
    carried = list(attachments(mail.as_bytes()))
    assert [name for name, _ in carried] == ["도면.pdf", "forwarded-1.eml"]
    forwarded = "\n".join(render_mail(carried[1][1]).lines)
    assert "원래 요청" in forwarded and "11월 30일" in forwarded
    assert list(attachments(carried[1][1])) == []


def actor(name):
    return {"Authorization": "Bearer web", "X-A-Actor-Key": name}


class Model:
    def __init__(self):
        self.trace = []

    def complete(self, stage, prompt, payload, schema):
        self.trace.append({"stage": stage, "status": "ok"})
        if stage == "A2.extract":
            source = next(s for s in payload["sources"] if "B-MP120" in s["text"])
            data = {"items": [{"text": "포장 수량 검토", "kind": "requirement",
                               "citation": {"source_id": source["id"], "quote": source["text"].splitlines()[0]}}]}
        elif stage == "A3.questions":
            # The model's question omits the part number, as model questions often do.
            data = {"questions": [{"requirement_id": "R001", "question": "상자당 포장 수량은?",
                                   "review_points": [{"kind": "customer", "requirement_id": "R001", "text": "포장 수량",
                                                      "reason": "고객 원문 요청", "source_requirement_ids": []}]}]}
        elif stage == "A3.route":
            data = {"primary_department": None, "support_departments": [], "evidence_ids": [], "rationale": "이력 없음"}
        elif stage == "A4.draft":
            data = {"statements": [], "open_questions": ["수량은?"]}
        else:
            raise AssertionError(stage)
        return schema.model_validate(data)


class Index:
    calls = []

    def __init__(self, *_args, **_kwargs):
        pass

    def routing_rules(self, company, division, as_of):
        return []

    def search(self, company, division, question, **kwargs):
        type(self).calls.append({"question": question, **kwargs})
        return []


def test_a3_routing_and_a4_evidence_search_with_the_rfq_codes(tmp_path, monkeypatch):
    config = tmp_path / "directory.json"
    config.write_text(json.dumps({
        "scopes": [{"company": "A", "division": "B", "owner": "owner", "departments": {"Lab": ["lab"]}}],
        "actor_tokens": {hashlib.sha256(n.encode()).hexdigest(): n for n in ("owner", "lab")}}))
    monkeypatch.setenv("OPTIDOCU_A_DIRECTORY", str(config))
    monkeypatch.setattr(api, "ModelClient", Model)
    monkeypatch.setattr(api, "HistoryIndex", Index)
    Index.calls = []
    root = tmp_path.resolve()
    settings = Settings(root, root / "storage", f"sqlite:///{root / 'state.db'}", api_token="web")
    with TestClient(create_app(settings)) as c:
        rfq = "# 견적 요청\n\nB-MP120 상자당 포장 수량을 회신해 주십시오. 도면 DWG-B-MP120/A 유지.\n".encode()
        intake = c.post("/api/v1/rfqs", files={"rfq": ("rfq.md", rfq)}, headers=actor("owner")).json()
        url = f"/api/v1/rfqs/{intake['id']}/a-pipeline"
        state = c.post(url, headers=actor("owner"), json={"company": "A", "division": "B"}).json()
        for path, who, extra in [("/a2", "owner", {}), ("/a3/propose", "owner", {}),
                                 ("/a3/confirm", "owner", {"decisions": [{"question_id": "Q001", "primary_department": "Lab"}]}),
                                 ("/a4/draft", "lab", {"question_id": "Q001", "department": "Lab"})]:
            response = c.post(url + path, headers=actor(who), json={"expected_revision": state["revision"], **extra})
            assert response.status_code == 200, (path, response.text)
            state = response.json()
    purposes = {call["purpose"]: call for call in Index.calls}
    assert set(purposes) == {"routing", "evidence"}
    for call in purposes.values():
        assert "B-MP120" not in call["question"]          # the question itself has no part number …
        assert {"b-mp120", "dwg-b-mp120"} <= set(call["codes"])   # … but the search still uses the RFQ's codes


@pytest.mark.parametrize("code", ["AB123", "123-AB"])
def test_item_code_variants_can_lift_the_exact_item(code):
    assert identifiers(f"대상: {code} · 12mm · 2026-09-01 · L01/L02") == [code.lower()]
    assert identifiers(f"{code}의 도면") == [code.lower()]
    passages = [code + "0", code + " 검사 기록"]
    assert fusion("x", passages, [0.6, 0.5], identifiers(code))[0] == 1
