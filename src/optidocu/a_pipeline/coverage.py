"""Determine which explicit customer obligations are covered by signed departmental replies."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from . import a3, a5
from .provider import ModelError


class PointAnswer(BaseModel):
    point_id: str
    status: Literal["answered", "partial", "unanswered", "uncertain"]
    quotes: list[str] = Field(description="Exact, independent fragments of the submitted answer; empty if absent")
    reason: str


class Coverage(BaseModel):
    points: list[PointAnswer]


_COVERAGE = """제출한 회신(answer)만 읽고 각 point_id의 질문에 실제로 답했는지 따로 판단한다.
points 전체를 정확히 한 번씩 반환한다. 회신에 아무 언급이 없으면 unanswered, 전제가 빠졌거나 요청 중 일부만
답하면 partial, 추정·가능성·모호한 조건이면 uncertain이다. 담당자 제출 여부나 다른 질문에 대한 답은 근거가 아니다.
answered는 그 점의 요청에 직접 응답한 경우다. 고객이 제공 가능 여부를 물으면 확정된 불가도 답이다.
고객이 자료를 제출해 달라고 한 경우 제공할 수 있다거나 제출할 예정이라는 말만으로 제출이 완료되지는 않는다.
질문이나 원문에서 알려 준 조건을 마치 담당자가 확인한 듯 덧붙이지 않는다. 원문(source)에는 고객의 요청이 있고
answer에는 부서가 확인한 사실이 있다. 정보가 없으면 생성하지 않는다. customer 점에 quotes는 고객 공개 가능한
독립 사실만 sentence 단위로, 마침표·조건·수식어를 포함한 완전한 원문 문장을 그대로 연속 인용한다. 수치와 그 단위·기준 시점·개정·범위·단서·부정·조건을 함께 보존한다.
내부 원가나 별도 답변, 확인 중인 쟁점을 떼어낼 수 없는 문구는 uncertain으로 처리한다.
조건부 가능은 고객이 그 조건을 제시했고 회신에 해당 조건이 명시되어 있거나 조건 자체에 대한 요청일 때만 완결이다.
내부 prerequisite/advisory는 해당 내부 질문 자체가 확인됐는지만 평가하고 고객용 인용을 만들 필요는 없다.
미언급 사항의 quotes는 빈 배열로 둔다. answered에는 최소 하나의 정확하고 완전한 연속 인용이 있어야 한다."""


def _complete_quote(answer, quote, starts, ends):
    """A proper substring may erase a qualifier or negation. Restore only terminal punctuation."""
    for start in starts:
        if not answer.startswith(quote, start):
            continue
        end = start + len(quote)
        if end in ends:
            return quote
        if end < len(answer) and answer[end] in ".。" and end + 1 in ends:
            return answer[start:end + 1]
    return None


def _bind_scope_quotes(answer, spans, quotes):
    """Keep a work statement and its explicit exclusion together for one customer point."""
    for (start, end), (next_start, next_end) in zip(spans, spans[1:]):
        previous, scope = answer[start:end], answer[next_start:next_end]
        if not re.search(r"(?:이번|해당)\s*(?:요구|요청|범위)에(?:는)?\s*없습니다[.。]?$", scope):
            continue
        pair = answer[start:next_end]
        if any(pair in quote for quote in quotes):
            continue
        if previous in quotes and scope in quotes:
            quotes = [pair if q == previous else q for q in quotes if q != scope]
        else:
            # An unquoted sentence has not been cleared for release.
            return None
    return quotes


def _point_observations(client, reply, points, requirements):
    answer = reply["answer"].strip()
    spans = list(a5.sentence_spans(answer))
    starts, ends = {a for a, _ in spans}, {b for _, b in spans}
    payload = {"answer": answer, "answer_status": reply["answer_status"], "department": reply["department"],
               "points": [{k: p[k] for k in ("point_id", "kind", "text", "requirement_id", "reason")}
                          for p in points],
               "source": {p["requirement_id"]: requirements[p["requirement_id"]]["text"] for p in points}}
    expected = {p["point_id"] for p in points}
    for attempt in range(2):
        mapped = client.complete("A5.coverage", _COVERAGE, payload, Coverage)
        ids = [row.point_id for row in mapped.points]
        if len(ids) == len(expected) and set(ids) == expected:
            break
        payload["validation_feedback"] = "모든 point_id를 빠짐없이 각각 한 번만 반환하세요."
    else:
        raise ModelError("회신 완결성 판정에 누락되거나 중복된 검토 항목이 있습니다.")
    result = {}
    for row in mapped.points:
        quotes = list(dict.fromkeys(q.strip() for q in row.quotes if q.strip()))
        grounded = all(quote in answer for quote in quotes)
        status, reason = row.status, row.reason
        if grounded and status == "answered":
            complete = [_complete_quote(answer, q, starts, ends) for q in quotes]
            if not all(complete):
                status, reason = "uncertain", "일부 구절만으로는 회신 원문의 전제와 공개 가능한 범위를 보존할 수 없습니다."
            else:
                quotes = complete
                if len(points) == 1 and points[0]["kind"] == "customer":
                    paired = _bind_scope_quotes(answer, spans, quotes)
                    if paired is None:
                        status, reason = "partial", "유지할 작업과 제외 범위를 함께 확인해 주세요."
                    else:
                        quotes = paired
        if not grounded or (status == "answered" and not quotes):
            status, reason, quotes = "uncertain", "담당자 제출문에서 판단 근거를 확인하지 못했습니다.", []
        result[row.point_id] = {"status": status, "reason": reason, "quotes": quotes}
    if reply["answer_status"] == "needs_clarification" and all(r["status"] == "answered" for r in result.values()):
        for row in result.values():
            row.update(status="uncertain", reason="담당자가 추가 확인을 요청했습니다.")
    return result


def _collect_points(requirements, assignments):
    questions = a5._assignments(assignments)
    points = {}
    for question in assignments:
        qid = question["question_id"]
        for point in a3.review_points_for(question, list(requirements.values())):
            rid, pid = point["requirement_id"], point["point_id"]
            if rid not in requirements or pid in points:
                raise ValueError("검토 항목 ID가 중복되거나 출처 요구가 없습니다.")
            departments = point.get("responsible_departments") or questions[qid]["departments"]
            if not departments or not set(departments) <= set(questions[qid]["departments"]):
                raise ValueError("검토 항목의 책임 부서는 확정된 질문의 배정 부서여야 합니다.")
            points[pid] = {**point, "question_id": qid, "departments": list(dict.fromkeys(departments))}
    return questions, points


def _project(client, requirements, questions, points, submissions):
    observed, projected = {}, []
    for ordinal, reply in enumerate(submissions, 1):
        dept, qid = reply["department"], reply["question_id"]
        allowed = {pid for pid, p in points.items() if p["question_id"] == qid and dept in p["departments"]}
        chosen = reply.get("target_point_ids", sorted(allowed))
        if (not allowed and not chosen and not reply.get("target_point_ids") and qid in questions
                and dept in questions[qid]["departments"] and all(p["question_id"] != qid for p in points.values())):
            # Old RFQs could assign a drawing-identity-only row without a customer obligation.
            continue
        if (not chosen or len(chosen) != len(set(chosen)) or not set(chosen) <= allowed
                or reply.get("status") != "submitted" or not reply.get("submitted_by")
                or not reply.get("answer", "").strip() or reply.get("answer_status") not in {"answered", "needs_clarification"}):
            raise ValueError("회신은 배정된 검토 항목에 대해 담당자가 직접 제출해야 합니다.")
        if any((pid, dept) in observed for pid in chosen):
            raise ValueError("검토 항목과 부서별로 유효한 회신은 하나여야 합니다.")
        mapped = _point_observations(client, reply, [points[pid] for pid in chosen], requirements)
        for pid, row in mapped.items():
            observed[pid, dept] = {**row, "department": dept, "submitted_by": reply["submitted_by"],
                                   "submission_ordinal": ordinal}
            if row["status"] == "answered":
                quotes = list(row["quotes"])
                if len(chosen) == 1:
                    answer = reply["answer"].strip()
                    for start, end in a5.sentence_spans(answer):
                        sentence = answer[start:end]
                        if a5._measurements(sentence)[0] and not any(sentence in q for q in quotes):
                            quotes.append(sentence)
                projected.append({**reply, "question_id": pid, "answer_status": "answered",
                                  "submitted_context": reply["answer"], "quoted_answers": quotes})
            elif (row["status"] == "partial" and len(chosen) == 1 and points[pid]["kind"] == "customer"
                  and len(points[pid]["departments"]) > 1 and reply["answer_status"] == "answered"):
                # A partial reply is ineligible for release but its firm counts still need comparison.
                answer = reply["answer"].strip()
                quoted = [sentence for _, sentence, _ in _signed_counts(answer)]
                if quoted:
                    projected.append({**reply, "question_id": pid, "partial_coverage": True,
                                      "submitted_context": answer, "quoted_answers": quoted})
    return observed, projected


_HEDGED_COUNT = re.compile(r"예상|전망|미정|잠정|조건부|검토 중|경우|가정|희망 수량")
_COUNT_ACTION = r"납품|공급|출하|생산|견적"
_INTEGER = r"[0-9]+(?:,[0-9]{3})*"
_COUNT = re.compile(rf"(?<![A-Za-z0-9_.,+-])({_INTEGER})\s*개(?![월년])")
_DECLARED_COUNT = re.compile(
    rf"(?P<scope>[\w-]+(?:[ \t]+[\w-]+)*)[ \t]+(?:"
    rf"(?P<quantity>{_INTEGER})[ \t]*개(?:를)?[ \t]*(?P<verb>{_COUNT_ACTION})(?:합니다|하겠습니다)"
    rf"|(?P<noun>{_COUNT_ACTION})[ \t]*수량(?:은|이)[ \t]*(?P<noun_quantity>{_INTEGER})[ \t]*개입니다)[.。]?"
)


def _signed_counts(answer):
    if a5._BOUNDS.search(answer) or _HEDGED_COUNT.search(answer):
        return
    for start, end in a5.sentence_spans(answer):
        sentence = answer[start:end]
        matches = list(_COUNT.finditer(sentence))
        if len(matches) == 1 and re.search(rf"(?:{_COUNT_ACTION})(?:이? 가능합니다|합니다|하겠습니다)", sentence):
            yield start, sentence, matches[0]


def _comparison_counts(answer):
    # Only align complete, single-clause declarations. Keep the entire scope and operation
    # in the key so a different lot, delivery period or activity stays independent.
    match = _DECLARED_COUNT.fullmatch(answer)
    if (match and not _COUNT.search(match["scope"]) and not a5._BOUNDS.search(answer)
            and not _HEDGED_COUNT.search(answer)
            and not re.search(r"추정|대략|예정|예시|(?:^|\s)약(?:\s|$)", match["scope"])):
        scope = " ".join(match["scope"].split())
        value = match["quantity"] or match["noun_quantity"]
        yield 0, answer, int(value.replace(",", "")), (scope, match["verb"] or match["noun"])
    # Keep the original comparison as well. Its whitespace matching also covers
    # line-wrapped replies that the single-clause grammar deliberately excludes.
    for start, sentence, count in _signed_counts(answer):
        template = answer[:start + count.start(1)] + "{수량}" + answer[start + count.end(1):]
        yield start, sentence, int(count[1].replace(",", "")), (" ".join(template.split()),)


def _compare_signed_counts(results, submissions):
    """Compare like-for-like firm counts even when coverage marked one reply partial."""
    comparisons = {}
    for ordinal, reply in enumerate(submissions, 1):
        targets = reply.get("target_point_ids", [])
        if len(targets) != 1 or targets[0] not in results or reply["answer_status"] != "answered":
            continue
        point = results[targets[0]]
        answer = reply["answer"].strip()
        if point["kind"] != "customer":
            continue
        for start, sentence, count, signature in _comparison_counts(answer):
            key = targets[0], signature
            claim = {"claim_id": f"signed-{ordinal}-{start}", "question_id": targets[0],
                     "department": reply["department"], "text": sentence,
                     "evidence_ids": reply.get("evidence_ids", []), "submitted_context": answer,
                     "polarity": "unknown", "condition_quote": ""}
            comparisons.setdefault(key, []).append((count, claim))
    # Report each set of conflicting replies once, even if both comparison methods match.
    reported = {}
    for (pid, _), entries in sorted(comparisons.items(), key=lambda item: -len(item[1])):
        if len({value for value, _ in entries}) < 2:
            continue
        point = results[pid]
        claims = [claim for _, claim in entries]
        departments = {claim["department"] for claim in claims}
        if len(departments) < 2:
            continue
        witnesses = {(c["department"], c["text"]) for c in claims}
        previous = reported.setdefault(pid, [])
        if any(witnesses <= group for group in previous):
            continue
        previous.append(witnesses)
        detail = ", ".join(f"{claim['department']} {value:,}개" for value, claim in entries)
        message = f"같은 조건의 부서별 회신 수량이 다릅니다. {detail}. 적용 수량을 재확인해 주세요."
        already_compared = any(g["status"] == "conflict" and witnesses <= {
            (c["department"], c["text"]) for c in g["claims"]} for g in point["groups"])
        if not already_compared:
            point["groups"].append({"group_id": f"{pid}-count-{len(point['groups']) + 1}", "relationship": "conflict",
                                    "status": "conflict", "reason": message, "requery": message,
                                    "scope_check": None, "claims": claims})
        point["status"] = "conflict"
        point["requery"].append(message)
        for reviewer in point["reviewers"]:
            for claim in claims:
                if claim["department"] == reviewer["department"] and claim["text"] not in reviewer["quotes"]:
                    reviewer["quotes"].append(claim["text"])


def _source_conflicts(source_ids, requirements):
    links = set()
    for rid in source_ids:
        if rid not in requirements:
            raise ValueError("확인 대상 원문 요구를 찾을 수 없습니다.")
        for other in requirements[rid].get("conflict_ids", []):
            if other not in requirements:
                raise ValueError("원문 상충 상대를 찾을 수 없습니다.")
            links.update([rid, other])
    return sorted(links)


def _point_results(points, assessments, observed):
    rows = {}
    for assessment in assessments:
        pid = assessment["question_id"]
        point = points[pid]
        reviewers = [observed.get((pid, dept), {"department": dept, "status": "pending", "quotes": [],
                                                "reason": "담당 부서의 회신을 기다리고 있습니다."})
                     for dept in point["departments"]]
        statuses = {r["status"] for r in reviewers}
        status = assessment["status"]
        if status != "conflict":
            if statuses - {"answered", "pending"}:
                status = "needs_review"
            elif "pending" in statuses:
                status = "pending"
        rows[pid] = {**assessment, **point, "status": status, "reviewers": reviewers,
                     "missing_departments": [r["department"] for r in reviewers if r["status"] == "pending"]}
    return rows


def _hold_mixed_customer_quotes(results):
    """A sentence that also asserts a held commitment cannot be released for a different item."""
    held = {p["requirement_id"] for p in results.values()
            if p["kind"] != "advisory" and p["status"] != "verified"}
    fragments = [(p["requirement_id"], r["submission_ordinal"], quote)
                 for p in results.values() if p["requirement_id"] in held
                 for r in p["reviewers"] for quote in r["quotes"]]
    for p in results.values():
        if p["kind"] != "customer" or p["status"] != "verified":
            continue
        for reviewer in p["reviewers"]:
            mixed = any(rid != p["requirement_id"] and n == reviewer["submission_ordinal"]
                        and (other in quote or quote in other) for quote in reviewer["quotes"]
                        for rid, n, other in fragments)
            if mixed:
                reviewer.update(status="uncertain", reason="보류한 고객 요청과 섞여 있어 별도 회신 문장이 필요합니다.")
                p["status"] = "needs_review"


def _add_reply_notices(point):
    missing = point["missing_departments"]
    if missing:
        point["requery"].append(f"{', '.join(missing)} 부서의 회신을 기다리고 있습니다.")
    for reviewer in point["reviewers"]:
        if reviewer["status"] not in {"answered", "pending"}:
            point["requery"].append(f"{reviewer['department']} 부서 회신 보완 요청. {reviewer['reason']}")


def _question_summaries(questions, results):
    rows = []
    for qid, question in questions.items():
        all_points = [p for p in results.values() if p["question_id"] == qid]
        required = [p for p in all_points if p["kind"] != "advisory"]
        statuses = {p["status"] for p in required}
        status = next((s for s in ("source_conflict", "conflict", "needs_review", "pending") if s in statuses), "verified")
        rows.append({**question, "question_id": qid, "status": status,
                     "missing_departments": sorted({d for p in required for d in p["missing_departments"]}),
                     "clarification_departments": sorted({r["department"] for p in required for r in p["reviewers"]
                                                          if r["status"] not in {"answered", "pending"}}),
                     "unmapped_claim_ids": [cid for p in required for cid in p["unmapped_claim_ids"]],
                     "requery": list(dict.fromkeys(reason for p in required for reason in p["requery"])),
                     "point_ids": [p["point_id"] for p in all_points],
                     "groups": [g for p in required for g in p["groups"]]})
    return rows


def reconcile_requirements(client, requirement_rows, assignments, submissions):
    requirements = {r["requirement_id"]: r for r in requirement_rows}
    if len(requirements) != len(requirement_rows):
        raise ValueError("고객 요구 ID가 중복되었습니다.")
    questions, points = _collect_points(requirements, assignments)
    observed, projected = _project(client, requirements, questions, points, submissions)
    comparison = {pid: {"question": p["text"], "requirement_id": p["requirement_id"],
                        "departments": p["departments"], "kind": p["kind"]} for pid, p in points.items()}
    assessments, cross, atoms = a5.assess_claims(client, comparison, projected, point_review=True)
    results = _point_results(points, assessments, observed)
    _compare_signed_counts(results, submissions)
    for p in results.values():
        sources = set(p.get("source_requirement_ids", [])) | {p["requirement_id"]}
        sources.update(requirements[p["requirement_id"]].get("source_requirement_ids", []))
        p["source_conflict_ids"] = _source_conflicts(sources, requirements)
        if p["source_conflict_ids"]:
            p["status"] = "source_conflict"

    _hold_mixed_customer_quotes(results)
    for point in results.values():
        _add_reply_notices(point)
    customer_items, targets, clarifications, eligible = [], [], {}, {}
    for rid, req in requirements.items():
        if not req.get("response_required", req.get("kind") not in {"drawing_identity", "source_condition"}):
            continue
        relevant = [p for p in results.values() if p["requirement_id"] == rid and p["kind"] != "advisory"]
        direct = [p for p in relevant if p["kind"] == "customer"]
        conflicts = set(_source_conflicts({rid, *req.get("source_requirement_ids", [])}, requirements))
        for p in relevant:
            conflicts.update(p["source_conflict_ids"])
        statuses = {p["status"] for p in relevant}
        status = next((s for s in ("conflict", "needs_review", "pending") if s in statuses), "verified")
        if conflicts:
            status = "source_conflict"
            originals = tuple(sorted(conflicts))
            clarification = clarifications.setdefault(originals, {
                "requirement_id": rid, "affected_requirement_ids": [], "source_requirement_ids": list(originals),
                "citations": {s: requirements[s].get("citations", []) for s in originals},
                "message": "상충하는 고객 원문의 적용 조건을 RFQ 주관 담당이 확인해 주세요."})
            clarification["affected_requirement_ids"].append(rid)
        elif not direct:
            status = "unassigned"
        item = {"requirement_id": rid, "text": req["text"], "status": status,
                "point_ids": [p["point_id"] for p in relevant],
                "question_ids": list(dict.fromkeys(p["question_id"] for p in relevant)),
                "source_conflict_ids": sorted(conflicts), "released_claims": []}
        customer_items.append(item)
        if status == "verified":
            for p in direct:
                for group in p["groups"]:
                    # Extra signed quantities are compared internally. Only coverage-approved
                    # quotations may enter the customer draft.
                    approved = {(r["department"], q) for r in p["reviewers"] for q in r["quotes"]}
                    claims = [c for c in group["claims"] if (c["department"], c["text"]) in approved]
                    if claims:
                        eligible[group["group_id"]] = (item, {**group, "claims": claims})
        elif not conflicts:
            for p in relevant:
                if p["status"] == "verified":
                    continue
                answered = all(r["status"] == "answered" for r in p["reviewers"])
                conflicting = {c["department"] for g in p["groups"] if g["status"] == "conflict" for c in g["claims"]}
                for reviewer in p["reviewers"]:
                    in_conflict = reviewer["department"] in conflicting
                    if reviewer["status"] == "pending" or (reviewer["status"] == "answered" and not answered and not in_conflict):
                        continue
                    targets.append({"requirement_id": rid, "point_id": p["point_id"],
                                    "question_id": p["question_id"], "department": reviewer["department"],
                                    "message": p["text"], "reason": (
                                        "; ".join(p["requery"]) if answered or in_conflict else reviewer["reason"])})

    chosen = a5.selected_claims(client, {gid: group for gid, (_, group) in eligible.items()})
    lines = ["요청하신 RFQ 검토 결과를 안내드립니다."]
    for gid, claim_ids in chosen.items():
        item = eligible[gid][0]
        for cid in claim_ids:
            claim = atoms[cid]
            item["released_claims"].append({"claim_id": cid, "text": claim["text"], "department": claim["department"]})
            if claim["text"] not in lines:
                lines.append(claim["text"])
    interim = not customer_items or any(item["status"] != "verified" for item in customer_items)
    if interim:
        lines.append("남은 요청 사항은 확인 후 회신드리겠습니다." if eligible else "요청 사항을 확인한 뒤 회신드리겠습니다.")
    return {"status": "interim" if interim else "ready_for_review", "customer_items": customer_items,
            "review_points": list(results.values()), "items": _question_summaries(questions, results),
            "customer_draft": "\n".join(lines), "cross_checks": cross, "requery_targets": targets,
            "customer_clarifications": list(clarifications.values()),
            "owner_options": ["send_interim", "wait_for_replies"] if interim else ["approve_final"],
            "owner_decision": None}
