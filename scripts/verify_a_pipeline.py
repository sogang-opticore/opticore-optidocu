"""Verify the private HTTP service with a fresh synthetic intake and scripted reviewer accounts."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import secrets
from email.message import EmailMessage
from pathlib import Path
from uuid import uuid4

import httpx
from openpyxl import Workbook

COMPANY = "회사 A"
DIVISION = "금속부품"
OWNER = "검증용-RFQ주관"
DEPARTMENTS = ["영업·견적", "생산기술", "품질", "구매·외주", "생산계획"]
COUNTING = "초도 출하 전에 치수검사가 가능한 시편은 7개입니다."
CORRECTED = "첫 출하 전 치수검사 가능 수량은 7개입니다."
DISAGREE = "초도 출하 전에 치수검사가 가능한 시편은 9개입니다."


def save(path, data):
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(path)


def prepare(root):
    # Identities belong only to the isolated demonstration deployment.
    roles = {d: [f"검증용-{d}"] for d in DEPARTMENTS}
    tokens = {who: secrets.token_urlsafe(32) for who in [OWNER, *(v[0] for v in roles.values())]}
    directory = {"scopes": [{"company": COMPANY, "division": DIVISION, "owner": OWNER, "departments": roles}],
                 "actor_tokens": {hashlib.sha256(token.encode()).hexdigest(): who for who, token in tokens.items()}}
    for filename, data in (("actors.json", tokens), ("directory.json", directory)):
        if (root / filename).exists():
            raise ValueError("Use an empty directory for new verification identities.")
    save(root / "actors.json", tokens)
    save(root / "directory.json", directory)


def fresh_mail(request, part):
    message = EmailMessage()
    message["From"], message["To"] = "purchasing@example.test", "rfq@example.test"
    message["Subject"] = f"{request} 신규 치수검사 문의"
    message.set_content(f"품번 {part}의 첫 출하 전에 치수를 검사할 수 있는 시편 수량을 알려 주세요.\n"
                        "동일한 요청을 첨부 검토표에도 기재했습니다.")
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "검토 요청"
    sheet.append(["대상 품번", "검토 항목"])
    sheet.append([part, "초도 출하 전 치수검사 가능 시편 수량을 회신해 주세요."])
    data = io.BytesIO()
    workbook.save(data)
    message.add_attachment(data.getvalue(), maintype="application",
                           subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           filename="검토표.xlsx")
    return message.as_bytes(), data.getvalue()


def verify(root, url, token_file, dataset):
    tokens = json.loads((root / "actors.json").read_text())
    client = httpx.Client(base_url=url, timeout=300, headers={
        "Authorization": "Bearer " + token_file.read_text().strip()})
    request = "VFY-" + uuid4().hex[:12].upper()
    part = "QZ-" + uuid4().hex[:8].upper()
    mail, sheet = fresh_mail(request, part)
    run_dir = root / request
    run_dir.mkdir()
    # Prove the identifiers and both attachment hashes are new to the frozen business dataset.
    digests = {hashlib.sha256(x).hexdigest() for x in (mail, sheet)}
    checked = 0
    for path in dataset.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert request.encode() not in data and part.encode() not in data
            assert hashlib.sha256(data).hexdigest() not in digests
            checked += 1
    assert checked
    journal = {"customer_request_id": request, "part": part, "dataset_files_checked": checked,
               "file_hashes": sorted(digests), "milestones": []}
    def step(label, response):
        if not response.is_success:
            raise RuntimeError(f"{label} returned {response.status_code}: {response.text[:1500]}")
        result = response.json()
        journal["milestones"].append({"action": label, "http": response.status_code,
                                      "revision": result.get("revision"), "stage": result.get("stage")})
        save(run_dir / "journal.json", journal)
        save(run_dir / "latest.json", result)
        print(label, response.status_code, result.get("revision", ""), flush=True)
        return result

    intake = step("A1.upload", client.post("/api/v1/rfqs", files={"rfq": ("inquiry.eml", mail, "message/rfc822")},
                                           data={"customer": "가상 검증 고객", "customer_request_id": request}))
    assert len(intake["documents"]) == 2
    journal.update(intake_id=intake["id"])
    save(run_dir / "intake.json", intake)
    endpoint = f"/api/v1/rfqs/{intake['id']}/a-pipeline"
    def identity(actor):
        return {"X-A-Actor-Key": tokens[actor]}
    state = step("A1.start", client.post(endpoint, json={"company": COMPANY, "division": DIVISION},
                                         headers=identity(OWNER)))
    def post(action, actor=OWNER, **fields):
        nonlocal state
        state = step(action, client.post(endpoint + "/" + action, headers=identity(actor),
                                         json={"expected_revision": state["revision"], **fields}))
        return state

    post("a2")
    reqs = state["requirements"]
    assert reqs and all(r["citations"] for r in reqs)
    cited_files = {c["filename"] for r in reqs for c in r["citations"]}
    assert {"inquiry.eml", "검토표.xlsx"} <= cited_files, cited_files
    post("a3/propose")
    proposals = state["questions"]
    assert proposals and any(len(q["retrieved_cases"]) >= 2 for q in proposals)
    save(run_dir / "proposals.json", proposals)
    # Test operator explicitly assigns the same review to two departments to exercise disagreement.
    decisions = [{"question_id": q["question_id"], "primary_department": "품질",
                  "support_departments": ["생산기술"] if i == 0 else []} for i, q in enumerate(proposals)]
    post("a3/confirm", decisions=decisions)
    qid = decisions[0]["question_id"]
    for q in decisions:
        for dep in [q["primary_department"], *q["support_departments"]]:
            post("a4/draft", question_id=q["question_id"], department=dep)
    for draft in state["drafts"]:
        sources = {source["source_id"]: source for source in draft["sources"]}
        assert any(source.get("kind") == "company_document" for source in sources.values())
        for statement in draft["statements"]:
            for citation in statement["citations"]:
                assert sources[citation["source_id"]].get("current_use") != "reference_only"
    save(run_dir / "drafts.json", state["drafts"])
    def submit(q, dep, answer):
        post("a4/submit", actor="검증용-" + dep, question_id=q, department=dep, answer=answer)
    for q in decisions:
        submit(q["question_id"], "품질", COUNTING)
    post("a5")
    pending = state["report"]
    assert pending["status"] == "interim"
    save(run_dir / "pending.json", pending)
    post("a5/decision", decision="wait_for_replies")
    submit(qid, "생산기술", DISAGREE)
    post("a5")
    conflict = state["report"]
    assert conflict["status"] == "interim" and "9개" not in conflict["customer_draft"]
    assert any(group.get("status") == "conflict" for item in conflict["items"] for group in item["groups"]), conflict
    save(run_dir / "conflict.json", conflict)
    post("a5/requery", question_id=qid, department="생산기술", message="검사 가능 시편 수가 서로 다릅니다. 수량을 재확인해 주세요.")
    post("a4/draft", question_id=qid, department="생산기술")
    submit(qid, "생산기술", CORRECTED)
    post("a5")
    report = state["report"]
    assert report["status"] == "ready_for_review" and "7개" in report["customer_draft"]
    post("a5/decision", decision="approve_final")
    assert state["report"]["owner_decision"]["decision"] == "approve_final"
    read = step("read-back", client.get(endpoint, headers=identity(OWNER)))
    assert read["report"] == state["report"]
    assert all(any(t["stage"].startswith(node) and t["status"] == "ok" and t.get("request_id")
                   for t in read["trace"]) for node in ("A2", "A3", "A4", "A5"))
    save(run_dir / "final.json", read)
    print("VERIFIED", request, intake["id"], run_dir, flush=True)


if __name__ == "__main__":
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("action", choices=("prepare", "verify"))
    arg.add_argument("--root", required=True, type=Path)
    arg.add_argument("--url", default="http://127.0.0.1:18105")
    arg.add_argument("--token-file", type=Path)
    arg.add_argument("--dataset", type=Path)
    args = arg.parse_args()
    os.umask(0o077)
    args.root.mkdir(parents=True, exist_ok=True)
    if args.action == "prepare":
        prepare(args.root)
    elif not args.token_file or not args.dataset:
        arg.error("verify requires --token-file and --dataset")
    else:
        verify(args.root, args.url, args.token_file, args.dataset)
