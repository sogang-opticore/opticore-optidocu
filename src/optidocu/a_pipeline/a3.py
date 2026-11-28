"""Question-level, company-scoped routing suggestions and explicit owner confirmation."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .provider import ModelClient, ModelError


PointKind = Literal["customer", "prerequisite", "advisory"]


class _ReviewPoint(BaseModel):
    requirement_id: str
    kind: PointKind
    text: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    source_requirement_ids: list[str] = Field(default_factory=list)


class _Question(BaseModel):
    requirement_id: str
    question: str = Field(min_length=1)
    review_points: list[_ReviewPoint] = Field(min_length=1)


class _Questions(BaseModel):
    questions: list[_Question]


class _PointComparison(BaseModel):
    check_id: str
    relation: Literal["restatement", "distinct", "uncertain"]
    customer_quote: str
    independent_fact: str


class _PointComparisons(BaseModel):
    comparisons: list[_PointComparison]


class _Suggestion(BaseModel):
    primary_department: str | None
    support_departments: list[str]
    evidence_ids: list[str]
    rationale: str = Field(min_length=1)


class _RuleSuggestion(_Suggestion):
    conditional_support_departments: list[str] = Field(description="미충족 조건이 성립해야 참여하는 등록 부서. 조건부 부서가 없으면 빈 배열.")


class ReviewPointEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    point_id: str
    kind: PointKind | None = None
    text: str | None = Field(default=None, min_length=1)
    reason: str | None = Field(default=None, min_length=1)
    responsible_departments: list[str] | None = Field(default=None, min_length=1)


class RoutingDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question_id: str
    question: str | None = None
    primary_department: str | None = None
    support_departments: list[str] | None = None
    review_points: list[ReviewPointEdit] | None = None


_QUESTIONS = """원문이 성적서에 기록하도록 요구하면 기록 가능 여부를 묻는다. 원문에 제출·송부 의무가 명시되지 않았으면 고객 요구에 제출·송부를 덧붙이지 않는다.
고객이 직접 요구한 응답과 이를 검토하기 위해 내부에서 추가한 확인을 구분하여
한국어로 부서 검토 질문을 만든다. 같은 담당이 함께 답할 수 있는 연관된 요구는 한 질문에 담을 수 있다.
questions[].requirement_id는 해당 질문의 대표 고객 요구 ID다. 각 질문에는 하나 이상의 독립된 review_points를 둔다.
요구 하나마다 customer 점검 항목을 전체 결과에서 정확히 한 번 생성하고, text에는 고객의 요청을 보존한다.
customer 점검 항목에 질문 작성자가 추가한 품번 개정·날짜·설비명 등의 요구를 덧붙이지 않는다.
추가할 내부 확인은 고객에게 답하는 것만으로 이미 해소되는 질문인지 먼저 살핀다. 고객이 요청한 값·가능
여부를 다른 말로 다시 묻는 항목은 customer 하나로 충분하다. 원문에서 이미 정해진 품번·요청 형식·대상은
그 값이나 적용 범위가 실제로 불분명하거나 충돌하는 경우에 확인한다. 내부 항목에는 고객 답과 독립해
확인해야 하는 사실을 명시한다. 그 사실이 달라지면 고객에게 답할 값 또는 가능 여부가 어떻게 달라지는지
reason에 설명할 수 있을 때만 prerequisite로, 고객 회신과 독립적인 준비 사항이면 advisory로 표시한다.
추가 확인 이유가 없으면 내부 질문을 억지로 만들지 않는다. 각 점검 항목의 requirement_id는 연결된 고객 요구,
reason은 이 분류와 필요성의 구체적 근거다. source_requirement_ids에는 그 결론에 영향을 주는
그 고객 요구의 allowed_source_requirement_ids에 있는 ID만 사용한다. 이 목록에는 해당 요구, 연결된 원문 조건,
상충하는 원문의 상대 ID가 포함된다. 해당 값이 없으면 빈 배열을 쓴다. questions 및 review_points의
requirement_id는 이번 requirements에 나오는 고객 요구 ID 중에서만 택한다. citations의 문서명·chunk_id와
context의 원문 조건을 고객 요구 ID로 쓰지 않는다. 상충한 두 고객 요구도 각각 한 번씩 보존하며
어느 값이 옳은지 결정하지 않는다. 배정·답변을 추측하지 않는다."""

_DISTINCT = """각 내부 확인이 연결된 고객 요구와 똑같은 사실을 다시 묻는지 독립적으로 비교한다.
대상, 시점, 수치·조건, 산출물, 요청 행동을 대조한다. 고객 요구에 완전하게 응답한 뒤에도 내부 질문의 답이
별도로 달라지거나 미확정일 수 있는 구체적인 경우를 먼저 찾는다. 가능 여부를 '확인한다'는 식으로 고객의
요청을 바꾸어 말했을 뿐이면 restatement이다. 이 경우 고객 원문에서 동일 내용을 나타내는 연속 구절 전체를
customer_quote에 그대로 넣고 independent_fact는 빈 문자열로 둔다. 다른 승인·원인·제약·근거나 실제
제출을 별도로 확인하는 등 독립적인 사실이 있으면 distinct, 확실히 판정하기 어려우면 uncertain과 함께
그 차이나 불확실성을 independent_fact에 적는다. 모든 check_id에 대해 정확히 한 번 판단한다."""

_ROUTE = """제공된 조직 목록과 이 질문에 대해 검색된 복수 과거 사례의 실제 배정 및 회신 근거로
이번 질문의 주관·협조 후보를 제안한다. rationale에서는 먼저 인용한 사례별로 case_id와 원문의 부서 표기를
사용해 확인한 행동을 적는다. 회신 문서의 department는 회신자를 나타낸다. 그 회신에서 과거 주관·협조까지
밝혔을 때만 해당 역할을 적는다. 공동 회신자 사이의 역할을 추정하지 않는다. 사례의 text와 department에
등장하지 않는 조직을 그 사례의 참여자로 쓰지 않는다. 과거 조직 코드와 이번 조직명 사이의 대응도 원문에
없으면 사실로 단정하지 않는다. 다음으로 그 업무 내용이 이번 후보 제안과 어떻게 관련되는지 설명한다.
직접적인 참여 이력이 없는 협조 후보는 이번 요구에서 검토가 필요한 업무와 근거의 한계를 적는다.
부서 참여를 뒷받침하지 않는 사례를 그 부서의 참여 근거로 인용하지 않는다.
과거 문서에 기록된 부서와 현 조직이 다를 수 있다. 조직 목록의 문자열만 사용한다. 근거를 확인할 수
없으면 primary_department는 null, support_departments는 빈 배열로 두고 사람이 보완할 사항을 적는다.
판단에 사용한 사례는 직접 근거에서 제외한 이유를 설명할 때도 case_id와 해당 evidence_id를 각각
rationale과 evidence_ids에 남긴다. 판단에 쓰지 않은 사례는 언급하지 않는다. Rationale은 한국어로 작성한다."""


def _needs_response(row):
    return row.get("response_required", row.get("kind") not in ("drawing_identity", "source_condition"))


_REPORT_RECORDING = re.compile(r"(?:성적서|검사보고서|측정보고서)[^.!?;。\n]*(?:기록|기재|반영|표기|수록|작성)")


def _ground_report_question(question, points, records):
    if not _REPORT_RECORDING.search(question):
        return question
    rows = [records[p["requirement_id"]] for p in points if p["kind"] == "customer"]
    for row in rows:
        related = [row, *(records[rid] for rid in row.get("source_requirement_ids", []) if rid in records)]
        if not any(_REPORT_RECORDING.search(c.get("quote", "")) for r in related for c in r.get("citations", [])):
            demands = " ".join(dict.fromkeys(r["text"].strip() for r in rows))
            return f"{demands} 위 요구를 충족할 수 있는지 확인해 주세요."
    return question


def _checked_questions(output, batch, sources_by_demand, records):
    direct = []
    questions = []
    for question in output.questions:
        if not question.question.strip() or question.requirement_id not in {p.requirement_id for p in question.review_points}:
            raise ValueError("질문 본문과 해당 질문에 연결된 대표 요구가 필요합니다.")
        points = []
        for point in question.review_points:
            rid = point.requirement_id
            if rid not in batch:
                raise ValueError(f"연결할 고객 요구 ID는 {sorted(batch)} 중 하나여야 합니다. context ID는 사용할 수 없습니다.")
            allowed_sources = sources_by_demand[rid]
            if not set(point.source_requirement_ids).issubset(allowed_sources):
                raise ValueError(f"{rid}의 source_requirement_ids는 {allowed_sources} 안에서만 선택하세요.")
            if not point.text.strip() or not point.reason.strip():
                raise ValueError("검토 항목의 질문과 분류 근거가 필요합니다.")
            demand = batch[rid]
            text = point.text.strip()
            if point.kind == "customer":
                direct.append(rid)
                text = demand["text"]  # The customer obligation is anchored by A2, not by the question writer.
            points.append({"kind": point.kind, "requirement_id": rid, "text": text,
                           "reason": point.reason.strip(), "source_requirement_ids": list(allowed_sources)})
        text = _ground_report_question(question.question.strip(), points, records)
        questions.append((question.requirement_id, text, points))
    if sorted(direct) != sorted(batch):
        raise ValueError("각 고객 요구에 정확히 하나의 customer 검토 항목이 필요합니다.")
    return questions


def _question_batch(client, batch, records, sources_by_demand):
    def prompt_row(r):
        return {k: r[k] for k in ("requirement_id", "text", "citations", "conflict_ids") if k in r}
    external_ids = {s for rid in batch for s in sources_by_demand[rid]} - batch.keys()
    payload = {"requirements": [{**prompt_row(r), "allowed_source_requirement_ids": sources_by_demand[rid]}
                                for rid, r in batch.items()],
               "context": [prompt_row(records[rid]) for rid in sorted(external_ids)]}
    for attempt in range(2):
        output = client.complete("A3.questions", _QUESTIONS, payload, _Questions)
        try:
            return _checked_questions(output, batch, sources_by_demand, records)
        except ValueError as exc:
            if attempt:
                if len(batch) == 1:
                    raise ModelError(f"A3 고객 요구·내부 질문 연결 검증 실패: {exc}") from None
                # Isolate independent obligations if the model repeatedly confuses their source IDs.
                return [q for rid, r in batch.items()
                        for q in _question_batch(client, {rid: r}, records, sources_by_demand)]
            payload["validation_feedback"] = str(exc)


def _questions(client, requirements):
    records = {r["requirement_id"]: r for r in requirements}
    demands = [r for r in requirements if _needs_response(r)]
    sources_by_demand = {}
    for demand in demands:
        rid = demand["requirement_id"]
        original = [rid, *demand.get("source_requirement_ids", [])]
        counterparts = [other for key in original for other in records[key].get("conflict_ids", [])]
        sources_by_demand[rid] = list(dict.fromkeys(original + counterparts))
    result = []
    for start in range(0, len(demands), 12):
        batch = {r["requirement_id"]: r for r in demands[start:start + 12]}
        result.extend(_question_batch(client, batch, records, sources_by_demand))
    return _remove_restatements(client, result, records)


def _remove_restatements(client, questions, records):
    candidates = {}
    for q_index, (_, _, points) in enumerate(questions):
        for p_index, point in enumerate(points):
            if point["kind"] != "customer":
                key = f"{q_index + 1}.{p_index + 1}"
                candidates[key] = {"check_id": key, "customer": records[point["requirement_id"]]["text"],
                                   "internal_check": point["text"], "reason": point["reason"]}
    if not candidates:
        return questions
    removed = set()
    checks = list(candidates.values())
    for start in range(0, len(checks), 12):
        batch = checks[start:start + 12]
        comparison = client.complete("A3.check_distinctness", _DISTINCT, {"checks": batch}, _PointComparisons)
        # Incomplete, misplaced or duplicate decisions establish no safe exclusion.
        if sorted(r.check_id for r in comparison.comparisons) != sorted(c["check_id"] for c in batch):
            continue
        for decision in comparison.comparisons:
            quote = decision.customer_quote.strip()
            if (decision.relation == "restatement" and not decision.independent_fact.strip()
                    and quote and quote in candidates[decision.check_id]["customer"]):
                removed.add(decision.check_id)
    result = []
    for q_index, (rid, question, points) in enumerate(questions):
        kept = [p for p_index, p in enumerate(points) if f"{q_index + 1}.{p_index + 1}" not in removed]
        if kept:
            primary = rid if any(p["requirement_id"] == rid for p in kept) else kept[0]["requirement_id"]
            result.append((primary, question, kept))
    return result


# Historical assignments must be attributable to a case passage. A reply author
# and the department proposed for the current question are separate facts.
_PAST_LEAD = re.compile(
    r"(?:주관|주도|총괄)(?:을)?\s*(?:했(?:다|습니다|으며|고)|하였(?:다|습니다|으며|고)|했던)"
    r"|(?:주관|주도|총괄)한\s*(?:이력|사례|기록|사실|전례)(?:이|가)?\s*"
    r"(?:확인(?:된다|됐다|되었다|되어|됩니다)|있(?:다|어|습니다)|명시|기재)"
    r"|주관\s*(?:부서|조직)?(?:였|이었)(?:다|습니다|으며)"
    r"|주관(?:\s*부서)?(?:으로|로)\s*(?:지정|배정|기록)(?:됐|되었)(?:다|습니다|으며)"
)


def _ground_past_leads(rationale, history):
    # Split on sentence boundaries, keeping identifiers, dimensions and quotes intact.
    sentences = re.split(r"(?<=[.!?])\s+|\n+", rationale)
    revised = []
    for sentence in sentences:
        passages = [hit for hit in history if hit.get("case_id") and hit.get("text") and re.search(
            rf"(?<![A-Za-z0-9_-]){re.escape(hit['case_id'])}(?![A-Za-z0-9_-])", sentence)]
        historical = passages or re.search(r"과거|당시|이전 사례", sentence)
        nominal_role = re.search(r"주관\s*부서[는은]\s+[^.,;!?]{1,30}?(?:이었다|였다|이다|입니다)(?=[.!?\s]|$)", sentence)
        if not (_PAST_LEAD.search(sentence) or (historical and nominal_role)):
            revised.append(sentence)
            continue
        if not historical and re.search(r"이번|현재 RFQ", sentence):
            revised.append(sentence)
            continue
        # Return only the original wording for historical roles. Never transfer
        # an assignment from a different actor, case or revision by matching keywords.
        if passages:
            revised.extend(f"{hit['case_id']} 인용 원문: «{hit['text']}»" for hit in passages)
        else:
            revised.append("과거 주관 부서는 해당 사례의 배정 원문을 확인해야 합니다.")
    return " ".join(revised) if revised != sentences else rationale


_SUPPORT_LIST = r"(?:협조\s*(?:부서|후보)(?:\s*(?:후보|목록))?|support_departments)"
_EXCLUSION = (r"(?:(?:포함|제안|지정|선정|등록)하지\s*않(?:았다|았습니다|는다|습니다)"
              r"|제외(?:했다|했습니다|한다|합니다|하였다|하였습니다))(?=$|[\s,])")


def _excluded_support(rationale, active_support, directory):
    """Match explicit exclusions from this proposal, scoped to the named department."""
    if not active_support:
        return []
    names = "|".join(re.escape(name) for name in sorted(directory, key=len, reverse=True))
    excluded = set()
    for sentence in re.split(r"[.!?;\n]", rationale):
        mentions = list(re.finditer(rf"(?<![가-힣A-Za-z0-9])(?:{names})", sentence))
        for index, mention in enumerate(mentions):
            department = mention.group()
            if department not in active_support:
                continue
            end = mentions[index + 1].start() if index + 1 < len(mentions) else len(sentence)
            clause = sentence[mention.end():end]
            scope = sentence[:mention.start()]
            periods = re.findall(r"과거|이전|당시|사례에서|H[0-9]+에서|이번|현재 제안|support_departments",
                                 scope + clause)
            if periods and periods[-1] not in {"이번", "현재 제안", "support_departments"}:
                continue
            if re.search(rf"{_SUPPORT_LIST}(?:에[서도는]*|[으]?로[는도]?)?\s*(?:{_EXCLUSION})", clause):
                excluded.add(department)
            elif re.search(rf"{_SUPPORT_LIST}에서\s*$", scope) and re.match(rf"(?:을|를)\s*(?:{_EXCLUSION})", clause):
                excluded.add(department)
    return [name for name in active_support if name in excluded]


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
            search: Callable[[str], list[dict]], *, inquiry_contacts=None, routing_rules=()) -> list[dict]:
    """Caller binds search to this company, division, as-of time and routing history."""
    directory = set(departments)
    if not directory or len(directory) != len(departments) or any(not d.strip() for d in departments):
        raise ValueError("회사·사업부에 등록된 고유한 부서 목록이 필요하다")
    if len({r["requirement_id"] for r in requirements}) != len(requirements):
        raise ValueError("검토할 요구 ID가 겹친다")
    questions = []
    for req_id, question, points in _questions(client, requirements):
        for point in points:
            contacts = (inquiry_contacts or {}).get(point["requirement_id"])
            if contacts:
                point["customer_inquiry_contacts"] = contacts
        hits = _history_for_question(search, question)
        payload = {"question": question, "departments": departments, "historical_cases": list(hits.values())}
        instruction = _ROUTE + (
            " 과거 주관 사실은 해당 사례에서 부서와 역할을 함께 명시한 원문으로만 설명한다."
            " 회신자와 검사·검토 참여 사실만 있으면 확인된 수행 내용만 서술한다."
            " 과거 업무 기록과 이번 주관·협조 제안의 이유를 별도 문장에 쓴다."
            " 배정 설명에는 이번 질문의 담당 업무와 그 판단에 필요한 근거만 적는다."
            " 일정이 배정과 무관하면 일정이나 그 유무를 언급하지 않는다."
            " 일정을 확인하는 질문은 제시된 날짜와 그때까지 요청한 행동을 연결한다."
            " 필요한 날짜를 확인할 수 없으면 확인할 항목으로 남긴다. 질문에 날짜가 없다는 이유로 RFQ 전체에 일정이 없다고 단정하지 않는다."
            " 날짜마다 고객이 그때까지 요청한 행동과 대상을 확인한다. 회신이나 견적 제출 기한만 있으면"
            " 고객 회신·제출 책임을 맡는 부서를 근거에서 찾는다. 날짜만으로 생산 또는 납품 일정 검토를 추가하지 않는다."
            " 납품·출하 가능성을 묻는 경우에는 그 가능성을 판단하는 부서를 주관으로 검토한다."
            " 회신 시한과 납품 목표일이 함께 있으면 두 날짜를 구분하고, 실질 검토와 고객 회신 역할을 각각 근거로 설명한다."
        )
        if routing_rules:
            payload["company_routing_rules"] = routing_rules
            payload["review_points"] = points
            hits.update((rule["evidence_id"], rule) for rule in routing_rules)
            instruction += " 질문이 제안서 기재나 회신 가능 여부를 묻는 형식이어도, 주검토 부서는 실제 검토 대상 업무를 기준으로 선택한다. 회사 운영규칙이 있으면 역할 정의와 주검토 기준을 함께 인용하여 등록된 부서를 제안할 수 있다. 업무가 불명확하면 미지정으로 두고 조건부 협조는 해당 조건이 확인될 때만 제안한다. 외부 수행 여부를 묻거나 대안을 검토 중인 질문은 외부 수행 확정이 아니다. 이때 외부 수행 시에만 참여하는 부서는 support_departments에서 제외하고 conditional_support_departments에 넣고 rationale에 충족 조건을 명시한다."
        for attempt in range(2):
            schema = _RuleSuggestion if routing_rules else _Suggestion
            decision = client.complete("A3.route", instruction, payload, schema)
            try:
                conditional = getattr(decision, "conditional_support_departments", [])
                _check_departments(decision.primary_department, conditional, directory)
                active_support = [d for d in decision.support_departments if d not in conditional]
                _check_departments(decision.primary_department, active_support, directory)
                if decision.primary_department and re.search(
                    r"(?:primary_department|주관\s*부서)(?:를|을|는|은)?\s*(?:null로\s*(?:두었|뒀|두고|둔다|둡니다)|미지정으로\s*(?:두었|뒀|두고|둔다|둡니다|남겼))",
                    decision.rationale, re.I,
                ):
                    if attempt:
                        decision.primary_department = None
                        decision.support_departments = []
                        active_support = []
                        conditional = []
                        decision.rationale = "주관 필드와 배정 설명이 재검토 후에도 달라 담당자가 배정을 확인해야 합니다."
                    else:
                        raise ValueError("주관 필드와 설명의 미지정 결론이 서로 다릅니다. 해당 질문의 근거를 다시 대조하세요.")
                excluded = _excluded_support(decision.rationale, active_support, directory)
                if excluded:
                    names = ", ".join(excluded)
                    if not attempt:
                        raise ValueError(f"협조 목록에는 {names}이(가) 있지만 설명에서는 제외했습니다. "
                                         "같은 근거로 이번 협조 목록과 설명을 다시 대조하세요.")
                    active_support = [name for name in active_support if name not in excluded]
                    decision.rationale = (f"담당자 확인 필요 — {names} 협조 여부. "
                                          "재검토 후에도 목록과 설명이 달라 협조 제안을 보류했습니다. "
                                          + decision.rationale)
                if any(e not in hits for e in decision.evidence_ids):
                    raise ValueError("검색 결과에 없는 배정 근거 ID다")
                if (decision.primary_department or active_support or conditional) and not decision.evidence_ids:
                    raise ValueError("근거 없는 부서 제안은 null과 빈 배열로 제출한다")
                break
            except ValueError as exc:
                if attempt:
                    raise ModelError(f"A3 배정안 검증 실패: {exc}") from None
                payload["validation_feedback"] = str(exc)
        evidence = list(dict.fromkeys(decision.evidence_ids))
        # Routing retrieves one passage per case. Include its source even when the
        # rationale discusses why that case cannot establish an assignment.
        for evidence_id, hit in hits.items():
            if not hit.get("case_id"):
                continue
            case_id = re.escape(hit["case_id"])
            if evidence_id not in evidence and re.search(
                rf"(?<![A-Za-z0-9_-]){case_id}(?![A-Za-z0-9_-])", decision.rationale
            ):
                evidence.append(evidence_id)
        cited_history = [hits[key] for key in evidence if hits[key].get("case_id")]
        decision.rationale = _ground_past_leads(decision.rationale, cited_history)
        qid = f"Q{len(questions) + 1:03d}"
        questions.append({
            "question_id": qid, "requirement_id": req_id, "question": question,
            "review_points": [{**point, "point_id": f"{qid}-P{i:02d}"} for i, point in enumerate(points, 1)],
            "primary_department": decision.primary_department, "support_departments": active_support,
            "conditional_support_departments": conditional,
            "rationale": decision.rationale, "evidence_ids": evidence, "case_ids": [hits[e]["case_id"] for e in evidence if hits[e].get("case_id")],
            "retrieved_cases": list(hits.values()), "status": "proposed",
        })
    return questions


def review_points_for(question, requirements=None):
    """Return the explicit contract, or ground a saved pre-contract question in its original A2 row."""
    if question.get("review_points"):
        return question["review_points"]
    rid = question["requirement_id"]
    row = next((r for r in (requirements or []) if r["requirement_id"] == rid), {})
    if row and not _needs_response(row):
        return []
    return [{"point_id": question["question_id"] + "-P01", "kind": "customer", "requirement_id": rid,
             "text": row.get("text", question["question"]), "reason": "이전 배정을 고객 요구에 연결했습니다.",
             "source_requirement_ids": list(dict.fromkeys([rid, *row.get("source_requirement_ids", [])])),
             "responsible_departments": [d for d in [question.get("primary_department"),
                                                     *question.get("support_departments", [])] if d]}]


def _confirm_points(proposal, edits, departments):
    by_id = {edit.point_id: edit for edit in edits}
    original = proposal["review_points"]
    if len(by_id) != len(edits) or by_id.keys() - {p["point_id"] for p in original}:
        raise ValueError("확정안에 중복되거나 다른 질문의 검토 항목이 있습니다.")
    result = []
    for point in original:
        edited = {**point, "responsible_departments": list(departments)}
        change = by_id.get(point["point_id"])
        if change:
            kind = change.kind or point["kind"]
            text = change.text or point["text"]
            if (kind == "customer") != (point["kind"] == "customer") or (kind == "customer" and text != point["text"]):
                raise ValueError("고객 원문 요구와 내부 검토 항목은 전환할 수 없습니다.")
            if (kind, text) != (point["kind"], point["text"]) and not change.reason:
                raise ValueError("내부 검토 변경 사유가 필요합니다.")
            assigned = change.responsible_departments or list(departments)
            if len(set(assigned)) != len(assigned) or set(assigned) - set(departments):
                raise ValueError("검토 항목 담당은 질문에 배정된 부서 중에서 지정해야 합니다.")
            edited.update(kind=kind, text=text, reason=change.reason or point["reason"], responsible_departments=assigned)
        result.append(edited)
    return result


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
        confirmed = {**proposal, "question": question, "primary_department": primary, "support_departments": support,
                     "status": "confirmed", "confirmed_by": actor, "original_suggestion": {
                         k: proposal[k] for k in ("question", "primary_department", "support_departments", "review_points")
                         if k in proposal}}
        if "conditional_support_departments" in proposal:
            confirmed["conditional_support_departments"] = [
                dep for dep in proposal["conditional_support_departments"] if dep != primary and dep not in support
            ]
        if proposal.get("review_points"):
            confirmed["review_points"] = _confirm_points(proposal, d.review_points or [], [primary, *support])
        elif d.review_points:
            raise ValueError("검토 항목 도입 이전 배정에는 새 항목 수정을 적용할 수 없습니다.")
        result.append(confirmed)
    return result
