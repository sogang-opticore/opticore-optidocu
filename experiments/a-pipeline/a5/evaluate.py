"""Replay the same signed replies through A5 for the source tree selected by PYTHONPATH."""
import hashlib
import json
from pathlib import Path

from optidocu.a_pipeline.a5 import reconcile


class FixedModel:
    """Fix the coverage decisions to isolate the signed-count check after model comparison."""

    def complete(self, stage, prompt, payload, schema):
        if stage == "A5.coverage":
            partial = payload["department"] == "영업"
            return schema(points=[
                {"point_id": p["point_id"], "status": "partial" if partial else "answered",
                 "quotes": [] if partial else [payload["answer"]],
                 "reason": "부분 회신으로 고정" if partial else "전체 회신으로 고정"}
                for p in payload["points"]
            ])
        if stage == "A5.compare":
            groups = []
            for point_id in payload["questions"]:
                claims = [{"claim_id": c["claim_id"], "polarity": "affirmed", "condition_quote": ""}
                          for c in payload["claims"] if c["question_id"] == point_id]
                if claims:
                    groups.append({"question_id": point_id, "claims": claims,
                                   "relationship": "single" if len(claims) == 1 else "equivalent",
                                   "reason": "고정 비교 응답", "requery": "", "customer_suitable": True})
            return schema(groups=groups)
        if stage == "A5.compose":
            return schema(lines=[{"group_id": g["group_id"], "claim_ids": [g["claims"][0]["claim_id"]]}
                                 for g in payload["verified_groups"]])
        raise ValueError(stage)


def replay(first, second):
    items = [("R1", "해당 수량을 확인해 주세요.", ["생산", "영업"]),
             ("R2", "성적서를 제공할 수 있습니까?", ["생산"])]
    requirements = [{"requirement_id": rid, "text": question} for rid, question, _ in items]
    points = [{"point_id": rid, "requirement_id": rid, "text": question, "kind": "customer",
               "reason": "고객 요청", "source_requirement_ids": [rid], "responsible_departments": depts}
              for rid, question, depts in items]
    assignment = {"question_id": "Q", "requirement_id": "R1", "question": "공급 관련 검토",
                  "status": "confirmed", "review_points": points, "primary_department": "생산",
                  "support_departments": ["영업"]}
    certificate = "성적서를 제공합니다."
    replies = [{"question_id": "Q", "target_point_ids": [rid], "status": "submitted",
                "submitted_by": dept, "answer_status": "answered", "department": dept, "answer": answer}
               for rid, dept, answer in [("R1", "생산", first), ("R1", "영업", second), ("R2", "생산", certificate)]]
    report = reconcile(FixedModel(), requirements=requirements, assignments=[assignment], submissions=replies)
    quantity, independent = report["customer_items"]
    targets = sorted([t["point_id"], t["department"]] for t in report["requery_targets"])
    return {
        "quantity_status": quantity["status"],
        "targets": targets,
        "quantity_in_draft": bool(quantity["released_claims"]) or any(
            answer in report["customer_draft"] for answer in [first, second]),
        "independent_released": independent["status"] == "verified" and certificate in report["customer_draft"],
    }


def main():
    data = Path(__file__).with_name("cases.json").read_bytes()
    cases = {}
    tp = fp = tn = fn = 0
    correct_targets = 0
    for name, expected, first, second in json.loads(data):
        outcome = replay(first, second)
        predicted = outcome["quantity_status"] == "conflict"
        tp += expected and predicted
        fp += not expected and predicted
        tn += not expected and not predicted
        fn += expected and not predicted
        # A partial reply always needs a follow-up. Ask the other signer only on a real conflict.
        targets = [["R1", "생산"], ["R1", "영업"]] if expected else [["R1", "영업"]]
        correct_targets += outcome["targets"] == targets
        cases[name] = {"expected_conflict": expected, **outcome}
    print(json.dumps({"cases_sha256": hashlib.sha256(data).hexdigest(),
                      "summary": {"true_positives": tp, "false_positives": fp, "true_negatives": tn,
                                  "false_negatives": fn, "correct_target_sets": correct_targets,
                                  "quantities_released": sum(c["quantity_in_draft"] for c in cases.values()),
                                  "independent_released": sum(c["independent_released"] for c in cases.values())},
                      "cases": cases}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
