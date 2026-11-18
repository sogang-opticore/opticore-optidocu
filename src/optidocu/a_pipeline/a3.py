"""Question-level, company-scoped routing suggestions and explicit owner confirmation."""
from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, ConfigDict, Field

from .provider import ModelClient, ModelError


class _Question(BaseModel):
    requirement_id: str
    question: str = Field(min_length=1)


class _Questions(BaseModel):
    questions: list[_Question]


class _Suggestion(BaseModel):
    primary_department: str | None
    support_departments: list[str]
    evidence_ids: list[str]
    rationale: str = Field(min_length=1)


class RoutingDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question_id: str
    question: str | None = None
    primary_department: str | None = None
    support_departments: list[str] | None = None


_QUESTIONS = """각 고객 요구마다 답변하려면 확인해야 하는 구체적인 검토 질문을 한국어로 만든다.
서로 독립된 부서 판단이 필요한 경우만 질문을 분리한다. 질문에는 해당 품번·개정·조건·기한 등
검색 및 판단에 필요한 원문 정보를 포함한다. 모든 requirement_id가 결과에 적어도 한 번 등장해야 한다.
배정·답변을 추측하지 않는다. 고객 요구에 없는 업무를 추가하지 않는다."""

_ROUTE = """제공된 조직 목록과 이 질문에 대해 검색된 복수 과거 사례의 실제 배정 및 회신 근거로
주관 부서와 필요한 협조 부서를 제안한다. 실제 주관·협조가 구분된 경우와 단순히 과거 참여·회신이
관찰된 경우를 rationale에서 구분한다. 증거가 약하거나 사례가 하나뿐이면 이유를 명시한다.
과거 문서에 기록된 부서와 현 조직이 다를 수 있다. 조직 목록의 문자열만 사용한다. 근거를 확인할 수
없으면 primary_department는 null, support_departments는 빈 배열로 두고 사람이 보완할 사항을 적는다.
실제 사용한 사례의 evidence_id만 evidence_ids에 넣는다. Rationale은 한국어로 작성한다."""


def _questions(client, requirements):
    result = []
    for start in range(0, len(requirements), 12):
        batch = requirements[start:start + 12]
        items = [{"requirement_id": r["requirement_id"], "text": r["text"]} for r in batch]
        expected = {r["requirement_id"] for r in items}
        payload = {"requirements": items}
        for attempt in range(2):
            output = client.complete("A3.questions", _QUESTIONS, payload, _Questions)
            asked = {q.requirement_id for q in output.questions}
            if asked == expected and all(q.question.strip() for q in output.questions):
                break
            if attempt:
                raise ModelError("A3 질문과 요구 ID가 대응하지 않는다")
            payload["validation_feedback"] = f"모든 입력 ID를 정확히 보존하고 질문을 작성한다: {sorted(expected)}"
        seen = set()
        for q in output.questions:
            key = (q.requirement_id, q.question.strip())
            if key not in seen:
                result.append(key)
                seen.add(key)
    return result


def _check_departments(primary, support, directory):
    if primary is not None and primary not in directory:
        raise ValueError("등록 조직 목록에 없는 주관 부서다")
    if any(d not in directory for d in support):
        raise ValueError("등록 조직 목록에 없는 협조 부서다")
    if len(support) != len(set(support)) or primary in support:
        raise ValueError("주관·협조 부서가 중복된다")


def _history_for_question(search, question):
    cases, hits = set(), {}
    for hit in search(question):
        case, evidence_id = hit["case_id"], hit["evidence_id"]
        if not case or not evidence_id:
            raise ValueError("배정 이력에 사례 또는 근거 ID가 없다")
        if case in cases:
            continue
        if evidence_id in hits:
            raise ValueError("다른 배정 사례가 같은 근거 ID를 사용한다")
        hits[evidence_id] = {k: hit[k] for k in (
            "evidence_id", "case_id", "text", "department", "kind", "doc_id", "revision", "source", "locator"
        ) if k in hit}
        cases.add(case)
    return hits


def propose(client: ModelClient, requirements: list[dict], departments: list[str],
            search: Callable[[str], list[dict]]) -> list[dict]:
    """Caller binds search to this company, division, as-of time and routing history."""
    directory = set(departments)
    if not directory or len(directory) != len(departments) or any(not d.strip() for d in departments):
        raise ValueError("회사·사업부에 등록된 고유한 부서 목록이 필요하다")
    if len({r["requirement_id"] for r in requirements}) != len(requirements):
        raise ValueError("검토할 요구 ID가 겹친다")
    questions = []
    for req_id, question in _questions(client, requirements):
        hits = _history_for_question(search, question)
        payload = {"question": question, "departments": departments, "historical_cases": list(hits.values())}
        for attempt in range(2):
            decision = client.complete("A3.route", _ROUTE, payload, _Suggestion)
            try:
                _check_departments(decision.primary_department, decision.support_departments, directory)
                if any(e not in hits for e in decision.evidence_ids):
                    raise ValueError("검색 결과에 없는 배정 근거 ID다")
                if (decision.primary_department or decision.support_departments) and not decision.evidence_ids:
                    raise ValueError("근거 없는 부서 제안은 null과 빈 배열로 제출한다")
                break
            except ValueError as exc:
                if attempt:
                    raise ModelError(f"A3 배정안 검증 실패: {exc}") from None
                payload["validation_feedback"] = str(exc)
        evidence = list(dict.fromkeys(decision.evidence_ids))
        questions.append({
            "question_id": f"Q{len(questions) + 1:03d}", "requirement_id": req_id, "question": question,
            "primary_department": decision.primary_department, "support_departments": decision.support_departments,
            "rationale": decision.rationale, "evidence_ids": evidence, "case_ids": [hits[e]["case_id"] for e in evidence],
            "retrieved_cases": list(hits.values()), "status": "proposed",
        })
    return questions


def confirm(proposals: list[dict], decisions: list[dict], departments: list[str], actor: str) -> list[dict]:
    """The authorized RFQ lead edits or accepts every suggestion. Original decisions remain auditable."""
    parsed = [RoutingDecision.model_validate(d) for d in decisions]
    if not actor.strip():
        raise ValueError("확정한 주관 담당자가 필요하다")
    by_id = {d.question_id: d for d in parsed}
    if len(parsed) != len(by_id) or set(by_id) != {p["question_id"] for p in proposals}:
        raise ValueError("모든 제안 질문에 대한 확정안을 한 번씩 제출한다")
    directory = set(departments)
    result = []
    for proposal in proposals:
        if proposal["status"] != "proposed":
            raise ValueError("제안 상태에서만 배정을 확정할 수 있다")
        d = by_id[proposal["question_id"]]
        question = proposal["question"] if d.question is None else d.question.strip()
        primary = d.primary_department if "primary_department" in d.model_fields_set else proposal["primary_department"]
        support = proposal["support_departments"] if d.support_departments is None else d.support_departments
        if not question or not primary:
            raise ValueError("확정하려면 검토 질문과 주관 부서가 필요하다")
        _check_departments(primary, support, directory)
        result.append({**proposal, "question": question, "primary_department": primary, "support_departments": support,
                       "status": "confirmed", "confirmed_by": actor, "original_suggestion": {
                           k: proposal[k] for k in ("question", "primary_department", "support_departments")}})
    return result
