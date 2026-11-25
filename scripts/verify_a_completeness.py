"""Live HTTP assertions for independent customer responses and conflicting originals.

Uses the isolated role accounts created by verify_a_pipeline.py prepare.
The test buyer and reviewers supply synthetic business facts.
"""
import argparse
import hashlib
import io
import json
import os
from email.message import EmailMessage
from pathlib import Path
from uuid import uuid4

import httpx
from openpyxl import Workbook

from verify_a_pipeline import COMPANY, DIVISION, OWNER, save


PACKING = "품번 {part}의 현행 표준 포장 기준을 확인했으며 이 품번의 상자당 포장 수량은 17개입니다."
CERTIFICATE = "초도 납품 때 국문 재질성적서 PDF를 함께 제공할 수 있습니다."
DEPARTMENT = "품질"


def inquiry(scenario, request, part):
    independent = f"품번 {part}의 현행 표준 포장 기준으로 한 상자에 포장되는 수량을 회신해 주세요."
    if scenario == "partial":
        body = independent
        requested = "초도 납품 시 국문 재질성적서 PDF의 제공 가능 여부를 회신해 주세요."
    else:
        body = independent + "\n초도 출하검사 지정 시편 수량은 정확히 13개입니다. 이 수량으로 검사 가능 여부를 회신해 주세요."
        requested = "초도 출하검사 지정 시편 수량은 정확히 29개입니다. 이 수량으로 검사 가능 여부를 회신해 주세요."
    wb = Workbook()
    ws = wb.active
    ws.title = "고객요청"
    ws.append(["적용 품번", "고객 지정 조건 및 회신 요청"])
    ws.append([part, requested])
    buffer = io.BytesIO()
    wb.save(buffer)
    mail = EmailMessage()
    mail["From"], mail["To"] = "buyer@example.test", "review@example.test"
    mail["Subject"] = f"{request} 신규 견적 문의"
    mail.set_content(body)
    mail.add_attachment(buffer.getvalue(), maintype="application",
                        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="요청조건.xlsx")
    return mail.as_bytes(), buffer.getvalue()


def original_check(dataset, request, part, mail, attachment):
    hashes = {hashlib.sha256(data).hexdigest() for data in (mail, attachment)}
    count = 0
    for path in dataset.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert all(x.encode() not in data for x in (request, part))
            assert hashlib.sha256(data).hexdigest() not in hashes
            count += 1
    assert count
    return count


def verify(args, client):
    tokens = json.loads((args.root / "actors.json").read_text())
    request, part = "COV-" + uuid4().hex[:12].upper(), "PK-" + uuid4().hex[:8].upper()
    packing = PACKING.format(part=part)
    mail, attachment = inquiry(args.scenario, request, part)
    count = original_check(args.dataset, request, part, mail, attachment)
    folder = args.root / request
    folder.mkdir()
    journal = {"scenario": args.scenario, "request": request, "part": part, "files_checked": count, "http": []}
    state = {}

    def received(name, response):
        journal["http"].append([name, response.status_code])
        save(folder / "journal.json", journal)
        print(request, name, response.status_code, flush=True)
        if not response.is_success:
            raise RuntimeError(response.text[:900])
        result = response.json()
        save(folder / "latest.json", result)
        return result

    intake = received("upload", client.post("/api/v1/rfqs", files={"rfq": ("inquiry.eml", mail, "message/rfc822")},
                                             data={"customer": "가상 검증 고객", "customer_request_id": request}))
    journal["intake_id"] = intake["id"]
    assert len(intake["documents"]) == 2
    endpoint = f"/api/v1/rfqs/{intake['id']}/a-pipeline"

    def post(action, actor=OWNER, **data):
        nonlocal state
        if state:
            data["expected_revision"] = state["revision"]
        state = received(action or "start", client.post(endpoint + ("/" + action if action else ""),
                         json=data, headers={"X-A-Actor-Key": tokens[actor]}))
        return state

    def owner_read():
        return received("read-back", client.get(endpoint, headers={"X-A-Actor-Key": tokens[OWNER]}))

    post("", company=COMPANY, division=DIVISION)
    requirements = post("a2")["requirements"]
    by_id = {r["requirement_id"]: r for r in requirements}
    packaging = {rid for rid, r in by_id.items() if "상자" in r["text"] or "포장" in r["text"]}
    assert len(packaging) == 1, requirements
    conflict_ids = {rid for rid, r in by_id.items() if r.get("conflict_ids")}
    affected = {rid for rid, r in by_id.items() if r.get("response_required", True)
                and set(r.get("source_requirement_ids", [rid])) & conflict_ids}
    if args.scenario == "conflict":
        assert affected.isdisjoint(packaging) and affected, requirements
        assert len(conflict_ids) >= 2 and not conflict_ids.intersection(packaging), requirements
        assert {c["filename"] for rid in conflict_ids for c in by_id[rid]["citations"]} == {"inquiry.eml", "요청조건.xlsx"}
    certificates = {rid for rid, r in by_id.items() if "성적서" in r["text"]}
    if args.scenario == "partial":
        assert len(certificates) == 1 and not conflict_ids, requirements
    proposals = post("a3/propose")["questions"]
    decisions = []
    for q in proposals:
        decision = {"question_id": q["question_id"], "primary_department": DEPARTMENT, "support_departments": []}
        decisions.append(decision)
    questions = post("a3/confirm", decisions=decisions)["questions"]
    save(folder / "confirmed.json", questions)
    reviewer = "검증용-" + DEPARTMENT
    for q in questions:
        assigned = {"question_id": q["question_id"], "department": DEPARTMENT}
        post("a4/draft", **assigned)
        # Every assigned department submits. One obligation gets no substantive reply;
        # in the conflicting-source case the reviewer expressly endorses the email value.
        customer_ids = {p["requirement_id"] for p in q["review_points"] if p["kind"] == "customer"}
        if args.scenario == "partial":
            # The department returns the same real-world-style reply to its assigned
            # questions. There is no statement about the certificate, even a negative one.
            answer = packing
        else:
            statements = [packing] if customer_ids & packaging else []
            if customer_ids & affected:
                statements.append("초도 출하검사는 13개로 수행할 수 있습니다.")
            answer = " ".join(statements) or "현행 사양을 검토 중입니다."
        post("a4/submit", actor=reviewer, answer=answer, **assigned)
    interim = post("a5")["report"]
    save(folder / "interim.json", interim)
    assert interim["status"] == "interim" and "approve_final" not in interim["owner_options"], interim
    assert "17개" in interim["customer_draft"], interim
    items = {item["requirement_id"]: item for item in interim["customer_items"]}
    assert all(items[rid]["status"] == "verified" for rid in packaging), items
    targets = interim["requery_targets"]
    protected = next((q["question_id"], p["point_id"]) for q in questions for p in q["review_points"]
                     if p["kind"] == "customer" and p["requirement_id"] in packaging)
    rejected = client.post(endpoint + "/a5/requery", headers={"X-A-Actor-Key": tokens[OWNER]},
                           json={"expected_revision": state["revision"], "department": DEPARTMENT,
                                 "question_id": protected[0], "point_id": protected[1],
                                 "message": "검증용 중복 재질의"})
    assert rejected.status_code == 409, rejected.text
    original_submissions = list(state["submissions"])
    journal["verified_point_requery_http"] = rejected.status_code
    if args.scenario == "partial":
        assert targets and {t["requirement_id"] for t in targets} == certificates, targets
        assert all(items[rid]["status"] != "verified" for rid in certificates), items
        assert CERTIFICATE not in interim["customer_draft"]
        # Follow ONLY the outstanding point. The original independent answer must survive.
        deliveries = [{k: t[k] for k in ("question_id", "department", "point_id")} for t in targets]
        for t, assigned in zip(targets, deliveries, strict=True):
            post("a5/requery", message=t["message"], **assigned)
        for assigned in deliveries:
            post("a4/draft", **assigned)
            post("a4/submit", actor=reviewer, answer=CERTIFICATE, **assigned)
        complete = post("a5")["report"]
        save(folder / "completed.json", complete)
        assert complete["status"] == "ready_for_review" and not complete["requery_targets"], complete
        assert "17개" in complete["customer_draft"] and "재질성적서" in complete["customer_draft"]
        original = next(s for s in original_submissions if s["question_id"] == protected[0])
        assert any(s["answer"] == original["answer"] and s["submitted_at"] == original["submitted_at"]
                   for s in state["submissions"])
        post("a5/decision", decision="approve_final")
    else:
        assert affected <= items.keys()
        assert all(items[rid]["source_conflict_ids"] and items[rid]["status"] != "verified"
                   for rid in affected), items
        clarifications = interim["customer_clarifications"]
        assert not targets and clarifications, interim
        originals = {c["filename"] for request_item in clarifications
                     for citations in request_item["citations"].values() for c in citations}
        assert originals == {"inquiry.eml", "요청조건.xlsx"}, clarifications
        assert all(not items[rid]["released_claims"] for rid in affected), items
        assert "13개" not in interim["customer_draft"] and "29개" not in interim["customer_draft"]
        post("a5/decision", decision="wait_for_replies")
    final = owner_read()
    save(folder / "final.json", final)
    assert any(t.get("request_id") and t["stage"].startswith("A5") for t in final["trace"])
    print("VERIFIED", args.scenario, request, intake["id"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=("partial", "conflict"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--url", default="http://127.0.0.1:18105")
    args = parser.parse_args()
    os.umask(0o077)
    with httpx.Client(base_url=args.url, timeout=300, headers={
            "Authorization": "Bearer " + args.token_file.read_text().strip()}) as client:
        verify(args, client)
