"""Consolidate submitted department replies and produce a source-locked customer draft."""
from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from optidocu.a_pipeline.provider import ModelClient

LOG = logging.getLogger(__name__)


class MappedClaim(BaseModel):
    claim_id: str
    polarity: Literal["affirmed", "denied", "conditional", "unknown"]
    condition_quote: str = Field(description="Exact scope or condition from this claim, empty when absent")


class Group(BaseModel):
    question_id: str
    relationship: Literal["single", "equivalent", "compatible", "conflict", "uncertain"]
    claims: list[MappedClaim] = Field(min_length=1)
    customer_suitable: bool
    reason: str
    requery: str


class Mapping(BaseModel):
    groups: list[Group]
    cross_checks: list[Group] = Field(default_factory=list, description="Same fact asserted on separate questions")


class ConditionFacet(BaseModel):
    claim_id: str
    anchor_quote: str = Field(min_length=1, description="Literal reference event or applicability phrase from the condition")
    timing: Literal["before", "after", "at", "during", "from", "until_inclusive", "none", "uncertain"]


class ScopeReview(BaseModel):
    relation: Literal["same", "disjoint", "overlap", "uncertain"]
    facets: list[ConditionFacet]
    reason: str = Field(min_length=1)
    distinguishing_case: str = Field(description="A situation allowed by one condition but not the other; empty if none")


class CustomerLine(BaseModel):
    group_id: str
    claim_ids: list[str] = Field(min_length=1)


class CustomerPlan(BaseModel):
    lines: list[CustomerLine]


_MAP = """동일 검토 질문의 제출된 회신 문장들을 사실별로 묶는다. 각 claim_id를 정확히 한 번 사용한다.
같은 질문 안에서 의미가 같은 문장은 equivalent, 서로 다른 적용 조건으로 양립 가능한 문장은 compatible,
같은 조건에서 결론이나 수치가 충돌하면 conflict, 판단 근거가 부족하거나 복합 문장으로 뜻이 불분명하면 uncertain,
다른 주장과 비교할 수 없는 독립된 사실 한 개는 single이다. 각 문장의 긍정/부정/조건부/모름과,
조건이 있으면 해당 조건 원문 그대로 condition_quote, 없으면 빈 문자열을 넣는다. 단위 환산, 한도와 범위,
대상·부품·개정·일정 조건을 구분한다. 내부 전용 정보나 고객에게 단정하기 어려운 내용이면 customer_suitable=false.
reason은 비교 근거, requery는 보완할 부서 확인 질문이다. 같은 질문의 상충 가능 항목을 별도 그룹으로 나누지 않는다.
그다음 서로 다른 질문에 같은 대상·규격·일정에 대한 판단이 있는지도 별도로 비교한다. 있으면 cross_checks에도
관련된 원문 claim_id들을 담고 question_id는 그중 한 질문 ID를 사용한다. 대상이 다른 주장은 묶지 않는다.
submitted_context가 있으면 인용을 전체 제출문과 반드시 대조한다. 인용에서 생략된 전제·조건·부정·희망·범위가
있으면 uncertain으로 보류한다. 고객 답변 인용에 별도 미확정 쟁점이나 내부 전용 내용이 섞이면 customer_suitable=false.
다른 review point의 부수적 정보를 하나의 답변으로 간주하지 않는다."""

_SCOPE = """제출 회신들에 쓰인 적용 조건만 독립적으로 대조한다. 동일한 결론이나 수치는 조건 동등성의 근거가 아니다.
각 condition_quote 안에서 기준 사건 또는 적용 대상을 밝히는 원문 anchor_quote를 그대로 뽑고,
그 사건과의 시간 관계를 timing으로 적는다. 시간 조건이 없으면 none, 모호하면 uncertain이다.
서로 다른 대상을 다루거나 개정, 기준 사건, 선후·포함 여부, 전제 중 하나라도 다를 수 있는 상황을 먼저 검토한다.
제출 원문과 검토 질문에서 같은 조건임이 뒷받침되면 same 및 빈 distinguishing_case, 동시에 참일 수 없는 조건이면
disjoint 및 그 근거 사례, 일부 겹치면 overlap, 둘의 관계를 원문으로 결정하기 어려우면 uncertain이다.
회사 관행이나 입력 밖의 사실을 가정해서 두 사건을 동일시하지 않는다. reason에 판단 근거를 짧게 쓴다."""


_COMPOSE = """고객에게 전달할 한국어 회신 초안에 넣을, 이미 검증한 부서 회신의 문장을 선택해 읽기 좋은 순서로 배치한다.
각 group_id에 대해 입력으로 제공된 claim_id만 선택한다. equivalent면 대표 문장 하나, compatible이면 조건별 문장 모두,
single이면 해당 문장을 선택한다. 수치·전제·부서 답변을 재작성하지 않는다. 보류 항목은 시스템이 별도로 안내한다."""


def _assignments(rows: list[dict]) -> dict[str, dict]:
    groups = {}
    for row in rows:
        qid = row["question_id"]
        if row.get("status") not in (None, "confirmed"):
            raise ValueError("Only confirmed assignments may be reconciled.")
        departments = ([row["department"]] if row.get("department") else
                       [row.get("primary_department"), *row.get("support_departments", [])])
        if not departments or not all(isinstance(d, str) and d.strip() for d in departments):
            raise ValueError("Every question needs a confirmed department.")
        info = groups.setdefault(qid, {"requirement_id": row.get("requirement_id", qid),
                                       "question": row["question"], "departments": []})
        if info["question"] != row["question"] or info["requirement_id"] != row.get("requirement_id", qid):
            raise ValueError("Inconsistent assignment for the same question.")
        info["departments"] = list(dict.fromkeys([*info["departments"], *departments]))
    if not groups:
        raise ValueError("No confirmed review questions.")
    return groups


# Multipliers use exact decimal arithmetic. Business days intentionally have their own dimension.
_UNITS = {}
for _dimension, _aliases in {
    "length": {"1": ["mm", "밀리미터"], "0.001": ["um", "μm", "µm", "마이크로미터"], "10": ["cm"], "1000": ["m"]},
    "mass": {"1": ["g"], "1000": ["kg"], "0.001": ["mg"]},
    "hours": {"1": ["h", "hr", "hours", "hour", "시간"], "24": ["d", "day", "days", "일", "일간"]},
    "business_days": {"1": ["영업일", "근무일", "business days", "business day", "working days", "working day"]},
    "percent": {"1": ["%", "퍼센트"]},
    "count": {"1": ["ea", "pcs", "개"]},
}.items():
    for _factor, _names in _aliases.items():
        for _name in _names:
            _UNITS[_name] = (_dimension, Decimal(_factor))
_UNIT_RE = "|".join(re.escape(k) for k in sorted(_UNITS, key=len, reverse=True))
_QUANTITY = re.compile(r"(?<![\w.])([+-]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(" + _UNIT_RE +
                       r")(?![a-zA-Zμµ])", re.I)
_NUMBER = re.compile(r"[+-]?\d+(?:,\d{3})*(?:\.\d+)?")
_REVISION = re.compile(r"\bRev(?:ision)?\.?\s*([a-zA-Z0-9]+)", re.I)
_BOUNDS = re.compile(r"[<>≤≥±~～]|이상|이하|초과|미만|최대|최소|이내|at (least|most)|up to|within|minimum|maximum", re.I)


def _measurements(text: str) -> tuple[list, list, list]:
    quantities = []
    for m in _QUANTITY.finditer(text):
        dimension, factor = _UNITS[m[2].lower()]
        quantities.append((dimension, Decimal(m[1].replace(",", "")) * factor))
    remaining = _QUANTITY.sub(" ", text)
    return (sorted(quantities), sorted(_NUMBER.findall(remaining)), sorted(_REVISION.findall(text.upper())))


def _review_scope(client, group: Group, atoms: dict, questions: dict) -> dict | None:
    quotes = {ref.claim_id: ref.condition_quote for ref in group.claims}
    if (group.relationship not in {"equivalent", "compatible", "conflict"}
            or len(set(quotes.values())) < 2 or not all(quotes.values())
            or any(not quote.strip() or quote not in atoms[cid]["text"] for cid, quote in quotes.items())):
        return None
    inputs = [{"claim_id": cid, "text": atoms[cid]["text"], "condition_quote": quote,
               "question": questions[atoms[cid]["question_id"]]["question"]} for cid, quote in quotes.items()]
    review = client.complete("A5.conditions", _SCOPE, {"claims": inputs}, ScopeReview)
    facets = {f.claim_id: f for f in review.facets}
    grounded = (len(review.facets) == len(quotes) and facets.keys() == quotes.keys()
                and all(f.anchor_quote.strip() and f.anchor_quote in quotes[cid] for cid, f in facets.items()))
    timings = {f.timing for f in review.facets}
    same = (grounded and review.relation == "same" and not review.distinguishing_case.strip()
            and len(timings) == 1 and "uncertain" not in timings)
    disjoint = grounded and review.relation == "disjoint" and bool(review.distinguishing_case.strip())
    return {**review.model_dump(), "verified_relation": "same" if same else "disjoint" if disjoint else "uncertain"}


def _verify(group: Group, atoms: dict, expected: set[str], scope: dict | None, *, internal: bool = False) -> tuple[str, str]:
    refs = group.claims
    entries = [atoms[r.claim_id] for r in refs]
    if any(r.condition_quote and r.condition_quote not in e["text"] for r, e in zip(refs, entries)):
        return "needs_review", "조건 인용이 제출된 문장과 일치하지 않습니다."
    conditions = {r.condition_quote.strip().casefold() for r in refs}
    same_scope = len(conditions) == 1 or bool(scope and scope["verified_relation"] == "same")
    if any(e.get("partial_coverage") for e in entries) and len(entries) > 1:
        if not (scope and scope["verified_relation"] == "same"):
            return "needs_review", "부분 회신과 다른 부서 회신이 같은 대상과 조건인지 확인해 주세요."
    if group.relationship == "conflict":
        if len({e["department"] for e in entries}) < 2 or not same_scope:
            return "needs_review", "동일한 조건에서 부서의 답변이 충돌하는지 확인해야 합니다."
        measured = [_measurements(e["text"]) for e in entries]
        if len({r.polarity for r in refs}) == 1 and measured[0][0] and all(v == measured[0] for v in measured):
            return "needs_review", "환산한 수치가 같아 수치 이외의 상충 근거를 확인해야 합니다."
        return "conflict", group.reason
    if group.relationship == "uncertain" or any(r.polarity == "unknown" for r in refs):
        return "needs_review", group.reason
    if not internal and not group.customer_suitable:
        return "needs_review", "담당자가 고객 공개 가능 범위를 확인해야 합니다."
    if len(refs) == 1:
        if len(expected) > 1 or group.relationship != "single":
            return "needs_review", "다른 담당 부서의 판단과 일치하는지 확인이 필요합니다."
        return "verified", group.reason
    if len({entry["department"] for entry in entries}) < len(expected):
        return "needs_review", "배정된 부서의 판단을 모두 대조하지 못했습니다."
    values = [_measurements(entry["text"]) for entry in entries]
    if group.relationship == "compatible":
        if ("" in conditions or len(conditions) != len(refs) or not scope
                or scope["verified_relation"] != "disjoint"):
            return "needs_review", "서로 다른 조건을 각 회신에서 확인해야 합니다."
        return "verified", group.reason
    if group.relationship != "equivalent":
        return "needs_review", "복수의 회신을 비교할 관계가 필요합니다."
    if len({r.polarity for r in refs}) > 1:
        return "needs_review", "긍정·부정 또는 조건부 판단이 다릅니다."
    if not same_scope:
        return "needs_review", "적용 조건이 같은지 확인이 필요합니다."
    if any(v != values[0] for v in values):
        plain_scalar = (all(len(q) == 1 and not nums and not rev for q, nums, rev in values)
                        and len({q[0][0] for q, _, _ in values}) == 1
                        and not any(_BOUNDS.search(e["text"]) for e in entries))
        if plain_scalar:
            return "conflict", "같은 조건에서 단위를 환산한 뒤에도 수치가 다릅니다."
        return "needs_review", "제출 수치·단위·개정 또는 범위를 대조해야 합니다."
    if any(_BOUNDS.search(e["text"]) for e in entries) and len({e["text"] for e in entries}) > 1:
        return "needs_review", "한도나 공차의 방향과 범위를 확인해야 합니다."
    return "verified", group.reason


_SENTENCE_BREAK = re.compile(r"\n+|(?<!\brev\.)(?<!\bno\.)(?<!e\.g\.)(?<!i\.e\.)(?<=[.!?。])\s+", re.I)


def sentence_spans(answer):
    """Offsets of complete submitted sentences; keep abbreviations and decimal points intact."""
    start = 0
    for end in [*(match.start() for match in _SENTENCE_BREAK.finditer(answer)), len(answer)]:
        segment = answer[start:end]
        if segment.strip():
            left = start + len(segment) - len(segment.lstrip())
            right = start + len(segment.rstrip())
            yield left, right
        start = end


def _collect(questions: dict, submissions: list[dict]) -> tuple[dict, dict]:
    accepted, atoms = {}, {}
    for reply in submissions:
        qid, department = reply["question_id"], reply["department"]
        if (qid not in questions or department not in questions[qid]["departments"]
                or reply.get("status") != "submitted" or not reply.get("submitted_by")
                or not reply.get("answer", "").strip()
                or reply.get("answer_status") not in {"answered", "needs_clarification"}):
            raise ValueError("A5 accepts explicit submissions from assigned departments.")
        if (qid, department) in accepted:
            raise ValueError("Provide only the active submission for each question and department.")
        accepted[qid, department] = reply
        answer = reply["answer"].strip()
        sentences = reply.get("quoted_answers") or [answer[a:b] for a, b in sentence_spans(answer)]
        for sentence in sentences:
            if sentence.strip():
                cid = f"C{len(atoms) + 1}"
                atoms[cid] = {"claim_id": cid, "question_id": qid, "department": department,
                              "text": sentence.strip(), "evidence_ids": reply.get("evidence_ids", [])}
                if reply.get("partial_coverage"):
                    atoms[cid]["partial_coverage"] = True
                if "submitted_context" in reply:
                    atoms[cid]["submitted_context"] = reply["submitted_context"]
    return accepted, atoms


def _comparison_key(group: Group) -> tuple:
    claims = frozenset((r.claim_id, r.polarity, r.condition_quote) for r in group.claims)
    return group.question_id, group.relationship, group.customer_suitable, claims


def assess_claims(client: ModelClient, questions: dict, submissions: list[dict], *, point_review=False):
    """Compare grounded facts; the point-level caller provides the complete original reply for context."""
    accepted, atoms = _collect(questions, submissions)
    mapped = (client.complete("A5.compare", _MAP, {"questions": questions, "claims": list(atoms.values())}, Mapping)
              if atoms else Mapping(groups=[]))
    by_question = defaultdict(list)
    coverage = Counter()
    for idx, group in enumerate(mapped.groups, 1):
        if group.question_id not in questions:
            raise ValueError("A5 returned a claim group for an unknown question.")
        refs = [r.claim_id for r in group.claims]
        if any(cid not in atoms or atoms[cid]["question_id"] != group.question_id for cid in refs):
            raise ValueError("A5 linked a statement outside its submitted question.")
        coverage.update(refs)
        scope = _review_scope(client, group, atoms, questions)
        question = questions[group.question_id]
        status, reason = _verify(group, atoms, set(question["departments"]), scope,
                                 internal=question.get("kind") in {"prerequisite", "advisory"})
        by_question[group.question_id].append({
            "group_id": f"G{idx}", "relationship": group.relationship, "status": status, "reason": reason,
            "scope_check": scope,
            "requery": group.requery, "claims": [dict(atoms[r.claim_id], polarity=r.polarity,
                                                     condition_quote=r.condition_quote) for r in group.claims]})

    local_comparisons = {_comparison_key(group) for group in mapped.groups}
    inconsistent_questions = set()
    cross_checks = []
    for group in mapped.cross_checks:
        ids = [r.claim_id for r in group.claims]
        if len(set(ids)) != len(ids) or not set(ids) <= atoms.keys():
            raise ValueError("A5 compared an invalid cross-question source.")
        related = sorted({atoms[cid]["question_id"] for cid in ids})
        if len(related) < 2:
            if _comparison_key(group) not in local_comparisons:
                inconsistent_questions.add(related[0])
                LOG.warning("A5 received inconsistent comparisons for %s", related[0])
            continue
        if group.question_id not in related:
            raise ValueError("A cross-question check requires multiple related questions.")
        reviewers = {atoms[cid]["department"] for cid in ids}
        scope = _review_scope(client, group, atoms, questions)
        status, reason = _verify(group, atoms, reviewers, scope,
                                 internal=all(questions[q].get("kind") in {"prerequisite", "advisory"} for q in related))
        cross_checks.append({"scope_check": scope, "question_ids": related, "claim_ids": ids, "status": status,
                             "relationship": group.relationship, "reason": reason, "requery": group.requery})

    items = []
    for qid, question in questions.items():
        missing = [d for d in question["departments"] if (qid, d) not in accepted]
        clarify = [d for d in question["departments"] if (qid, d) in accepted
                   and accepted[qid, d]["answer_status"] == "needs_clarification"]
        groups = by_question[qid]
        gaps = [cid for cid, atom in atoms.items() if atom["question_id"] == qid and coverage[cid] != 1]
        compared = [c for c in cross_checks if qid in c["question_ids"]]
        issues = [g["requery"] or g["reason"] for g in [*groups, *compared] if g["status"] != "verified"]
        if qid in inconsistent_questions:
            issues.append("동일 질문의 회신에 대한 비교 결과가 서로 다릅니다. 원문을 대조해 주세요.")
        if gaps:
            issues.append("일부 회신 문장이 누락되거나 중복되어 원문 대조가 필요합니다.")
        if clarify:
            issues.append(f"{', '.join(clarify)} 부서에서 추가 확인을 요청했습니다.")
        if missing and not point_review:
            issues.append(f"{', '.join(missing)} 부서의 회신을 기다리고 있습니다.")
        status = "conflict" if any(g["status"] == "conflict" for g in [*groups, *compared]) else (
            "pending" if missing else "needs_review" if issues else "verified")
        items.append({"question_id": qid, **question, "status": status, "missing_departments": missing,
                      "clarification_departments": clarify, "unmapped_claim_ids": gaps, "groups": groups,
                      "requery": issues})

    return items, cross_checks, atoms


def selected_claims(client, verified):
    plan = (client.complete("A5.compose", _COMPOSE, {"verified_groups": list(verified.values())}, CustomerPlan)
            if verified else CustomerPlan(lines=[]))
    selected = {}
    for line in plan.lines:
        if line.group_id not in verified or line.group_id in selected:
            raise ValueError("A5 draft referred to an unavailable claim group.")
        group = verified[line.group_id]
        offered = {r["claim_id"] for r in group["claims"]}
        chosen = list(dict.fromkeys(line.claim_ids))
        if (not set(chosen) <= offered or (group["relationship"] == "compatible" and set(chosen) != offered)):
            raise ValueError("A5 draft omitted a condition or cited an unknown claim.")
        selected[line.group_id] = chosen
    if selected.keys() != verified.keys():
        raise ValueError("A5 customer draft omitted a verified group.")
    return selected


def reconcile(client: ModelClient, *, assignments: list[dict], submissions: list[dict],
              requirements: list[dict] | None = None) -> dict:
    if requirements is not None:
        from .coverage import reconcile_requirements
        return reconcile_requirements(client, requirements, assignments, submissions)
    items, cross_checks, atoms = assess_claims(client, _assignments(assignments), submissions)
    verified = {g["group_id"]: g for item in items if item["status"] == "verified" for g in item["groups"]}
    selected = selected_claims(client, verified)
    # Render only the approved source text. Never put conflict reasons, internal citations, or a guessed value in the letter.
    group_item = {g["group_id"]: item for item in items for g in item["groups"]}
    lines = ["요청하신 RFQ 검토 결과를 안내드립니다."]
    for gid, chosen in selected.items():
        tag = group_item[gid]["requirement_id"]
        for cid in chosen:
            lines.append(f"- {tag}: {atoms[cid]['text']}")
    for item in items:
        if item["status"] != "verified":
            lines.append(f"- {item['requirement_id']} ({item['question_id']}): 내부 검토 후 회신드리겠습니다.")
    interim = any(item["status"] != "verified" for item in items)
    return {"status": "interim" if interim else "ready_for_review", "items": items,
            "customer_draft": "\n".join(lines), "cross_checks": cross_checks, "owner_options": (
                ["send_interim", "wait_for_replies"] if interim else ["approve_final"]), "owner_decision": None}


def decide_response(report: dict, *, actor: str, decision: str) -> dict:
    """Record the authorized RFQ owner's decision. Sending mail is outside the pipeline."""
    if not actor.strip() or decision not in report["owner_options"] or report.get("owner_decision"):
        raise ValueError("Invalid owner decision for the current review.")
    return {**report, "owner_decision": {"actor": actor.strip(), "decision": decision,
                                        "at": datetime.now(timezone.utc).isoformat()}}
