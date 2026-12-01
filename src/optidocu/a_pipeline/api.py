"""HTTP commands for scoped RFQ review, including authenticated department submissions."""
import hashlib
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from optidocu.backend.schemas import ErrorEnvelope
from optidocu.backend.service import ServiceError
from optidocu.backend.ssh_intakes import check_start

from . import a2, a3, a4, a5, export, review
from .revisions import coordinate_comparisons
from .contacts import draft_contact_context, link_inquiry_contacts
from .history import HistoryIndex
from .retrieval import identifiers
from .provider import ModelClient, ModelError
from .sources import collect
from .state import WorkflowStore, conflict, directory, now


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Start(Input):
    company: str = Field(min_length=1)
    division: str = Field(min_length=1)
    drawing_ids: list[UUID] = Field(default_factory=list)


class Command(Input):
    expected_revision: int = Field(ge=0)


class SourceReview(Command):
    warning_index: int = Field(ge=0)
    decision: Literal["covered", "drawing_reference"]
    rationale: str = Field(min_length=1, max_length=2000)
    requirement_id: str | None = Field(default=None, min_length=1)


class Confirmation(Command):
    decisions: list[a3.RoutingDecision]


class Assigned(Command):
    question_id: str
    department: str
    point_id: str | None = Field(default=None, min_length=1)


class Submission(Assigned):
    answer: str = Field(min_length=1, max_length=100000)
    status: str = "answered"
    evidence_ids: list[str] = Field(default_factory=list)


class Requery(Assigned):
    message: str = Field(min_length=1, max_length=10000)


class Decision(Command):
    decision: str


class DraftEdit(Command):
    customer_draft: str = Field(min_length=1, max_length=100000)


class MatrixRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement_id: str
    requirement: str
    citations: list[dict]
    departments: list[str]
    replies: list[dict]
    released: list[str]
    status: str
    status_label: str
    notes: list[str]


class Matrix(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intake_id: str
    revision: int
    report_status: str | None
    final: bool
    rows: list[MatrixRow]


class DepartmentView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intake_id: str
    company: str
    division: str
    revision: int
    stage: str
    updated_at: str
    questions: list[dict]
    requirements: list[dict]
    drafts: list[dict]
    submissions: list[dict]
    requeries: list[dict]


class OwnerView(DepartmentView):
    owner: str
    as_of: str
    drawing_ids: list[str]
    sources: list[dict]
    warnings: list[dict]
    a2_reviews: list[dict] = Field(default_factory=list)
    events: list[dict]
    trace: list[dict]
    submission_history: list[dict]
    previous_reports: list[dict]
    report: dict | None


class ScopeAccess(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company: str
    division: str
    is_owner: bool
    departments: list[str]      # The owner gets every department of the scope (A3 choices); others their own.
    my_departments: list[str]


class Me(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor: str
    scopes: list[ScopeAccess]


class PendingReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question_id: str
    point_id: str
    kind: str
    department: str
    requery_open: bool


class WorkflowSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intake_id: str
    company: str
    division: str
    revision: int
    stage: str
    updated_at: str
    is_owner: bool
    my_departments: list[str]
    closed: bool                # The owner approved the final reply; every command is refused from here.
    report_status: str | None   # Owner only, like the report itself.
    owner_decision: str | None
    pending_replies: list[PendingReply]


class Workflows(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflows: list[WorkflowSummary]


def _access(scope, actor):
    return actor in scope["owners"], [d for d, members in scope["departments"].items() if actor in members]


def _pending_replies(state, departments):
    """Confirmed review points still waiting for a reply from one of these departments."""
    rows = []
    for question in state["questions"]:
        if question["status"] != "confirmed":
            continue
        qid = question["question_id"]
        assigned = [question["primary_department"], *question["support_departments"]]
        for dept in dict.fromkeys(d for d in assigned if d in departments):
            points = [p for p in a3.review_points_for(question, state["requirements"])
                      if dept in p.get("responsible_departments", assigned)]
            ids = [p["point_id"] for p in points]
            for point in points:
                pid = point["point_id"]
                if any(_pair(s, qid, dept) and pid in s.get("target_point_ids", ids) for s in state["submissions"]):
                    continue
                rows.append({"question_id": qid, "point_id": pid, "kind": point["kind"], "department": dept,
                             "requery_open": any(_pair(r, qid, dept) and r.get("point_id") == pid
                                                 and r.get("status") == "open" for r in state["requeries"])})
    return rows


def _summary(state, scope, actor):
    """One row of the actor's workflow list, or None when the RFQ is not the actor's work."""
    owner, mine = _access(scope, actor)
    if not owner and not any(q["status"] == "confirmed" and set(mine) & {q["primary_department"], *q["support_departments"]}
                             for q in state["questions"]):
        return None
    report = state["report"] or {}
    decision = (report.get("owner_decision") or {}).get("decision")
    closed = decision == "approve_final"
    return {**{key: state[key] for key in ("intake_id", "company", "division", "revision", "stage", "updated_at")},
            "is_owner": owner, "my_departments": mine, "closed": closed,
            "report_status": report.get("status") if owner else None,
            "owner_decision": decision if owner else None,
            "pending_replies": [] if closed else _pending_replies(state, list(scope["departments"]) if owner else mine)}


def _scope(configuration, company, division):
    for row in configuration["scopes"]:
        if row["company"] == company and row["division"] == division:
            return row
    raise ServiceError("scope_denied", "이 회사·사업부의 지정 권한이 필요합니다.", 403)


def _allowed(condition):
    if not condition:
        raise ServiceError("actor_denied", "이 작업의 담당 권한이 필요합니다.", 403)


def _require(condition, message):
    if not condition:
        raise conflict(message)


def _pair(row, question_id, department):
    return row["question_id"] == question_id and row["department"] == department


def _find_question(state, question_id, department):
    for row in state["questions"]:
        if row["question_id"] == question_id and row["status"] == "confirmed":
            if department in [row["primary_department"], *row["support_departments"]]:
                return row
    raise conflict("해당 부서에 확정 배정된 질문이 없습니다.")


def _archive_report(state):
    if state["report"]:
        state["previous_reports"].append(state["report"])
        state["report"] = None


def _view(state, scope, actor):
    # Older snapshots predate use labels. Keep the original selections visible;
    # archived submissions may no longer have the source metadata from submission time.
    def present_submission(row):
        if "selected_sources" in row:
            return row
        return {**row, "selected_sources": [{"source_id": key, "use_label": "용도 미기록"}
                                            for key in row.get("evidence_ids", [])]}

    state = {**state,
             "drafts": [{**row, "sources": [{**src, "use_label": a4.source_use(src)}
                                            for src in row.get("sources", [])]} for row in state["drafts"]],
             "submissions": [present_submission(row) for row in state["submissions"]]}
    if actor in scope["owners"]:
        sources = {s["chunk_id"]: s for s in state["sources"]}
        warnings = []
        for warning in state["warnings"]:
            options = review.review_options(warning, sources, state["requirements"])
            warnings.append({**warning, "review_options": options} if options else warning)
        return {**state, "warnings": warnings, "submission_history": [present_submission(row) for row in state["submission_history"]]}
    allowed = {k for k, v in scope["departments"].items() if actor in v}
    _allowed(bool(allowed))
    questions, reqs = [], set()
    for row in state["questions"]:
        assigned = [row.get("primary_department"), *row.get("support_departments", [])]
        if row["status"] != "confirmed" or not allowed.intersection(assigned):
            continue
        points = [p for p in a3.review_points_for(row, state["requirements"])
                  if allowed.intersection(p.get("responsible_departments", assigned))]
        if not points:
            continue
        public = {k: row[k] for k in ("question_id", "requirement_id", "question", "status", "primary_department",
                                      "support_departments")}
        questions.append({**public, "review_points": points})
        reqs.update(r for p in points for r in [p["requirement_id"], *p.get("source_requirement_ids", [])])
    ids = {q["question_id"] for q in questions}
    return {**{key: state[key] for key in ("intake_id", "company", "division", "revision", "stage", "updated_at")},
            "questions": questions, "requirements": [r for r in state["requirements"] if r["requirement_id"] in reqs],
            **{key: [r for r in state[key] if r["question_id"] in ids and r["department"] in allowed]
               for key in ("drafts", "submissions", "requeries")}}


def _department_action(action, state, data, actor, backend, client):
    qid, dept = data["question_id"], data["department"]
    question = _find_question(state, qid, dept)
    points = {p["point_id"]: p for p in a3.review_points_for(question, state["requirements"])
              if dept in p.get("responsible_departments", [question["primary_department"], *question["support_departments"]])}
    _require(bool(points), "이 부서에 배정된 검토 항목이 없습니다.")
    report = state["report"]
    if report is None and state["previous_reports"]:
        previous = state["previous_reports"][-1]
        revision = previous.get("generated_revision")
        if revision is not None and not any(e["action"] == "a4/submit" and e["revision"] > revision
                                             for e in state["events"]):
            report = previous
    outstanding = [r for r in state["requeries"] if _pair(r, qid, dept) and r.get("status") == "open"]
    point_id = data.get("point_id")
    if point_id is not None:
        _require(point_id in points, "이 질문에 속하는 검토 항목을 지정하세요.")
    elif action == "a5/requery" and points:
        candidates = {t["point_id"] for t in (report or {}).get("requery_targets", []) if _pair(t, qid, dept)}
        if len(points) == 1:
            point_id = next(iter(points))
        elif len(candidates) == 1:
            point_id = next(iter(candidates))
        else:
            raise conflict("재질의할 검토 항목을 하나 지정하세요.")
    elif outstanding:
        _require(len(outstanding) == 1, "열린 재질의가 여러 건입니다. 검토 항목을 지정하세요.")
        point_id = outstanding[0]["point_id"]

    def active(row):
        if not _pair(row, qid, dept):
            return False
        return point_id is None or point_id in row.get("target_point_ids", points)

    current = next((r for r in state["submissions"] if active(r)), None)
    draft = next((r for r in state["drafts"] if _pair(r, qid, dept) and r.get("point_id") == point_id), None)
    opened = next((r for r in outstanding if r["point_id"] == point_id), None)
    if action == "a5/requery":
        _require(report is not None or state["stage"] in {"A4", "A5.requery"}, "부서 검토를 먼저 시작하세요.")
        _require(not opened, "해당 항목의 재질의가 이미 열려 있습니다.")
        if point_id:
            if question.get("review_points"):
                _require(report is not None, "최신 제출문으로 A5를 검토한 뒤 재질의하세요.")
            # Source conflicts are the owner's customer-clarification task, not a vote by departments.
            req = points[point_id]["requirement_id"]
            dependencies = {req, *points[point_id].get("source_requirement_ids", [])}
            _require(not any(r.get("conflict_ids") and r["requirement_id"] in dependencies
                             for r in state["requirements"]), "고객 원문이 상충합니다. 주관 담당이 원문을 확인하세요.")
            if report and "requery_targets" in report and (
                    report.get("status") == "interim" or len(question.get("review_points", [])) > 1):
                _require(any(t["point_id"] == point_id and _pair(t, qid, dept) for t in report["requery_targets"]),
                         "현재 회신에서 이 부서에 재질의할 미해결 항목이 아닙니다.")
                _require(not any(_pair(r, qid, dept) and r.get("point_id") == point_id
                                 and r.get("report_revision") == report.get("generated_revision")
                                 for r in state["requeries"] if report.get("generated_revision") is not None),
                         "같은 재질의를 이미 처리했습니다. 최신 제출문으로 A5를 다시 검토하세요.")
        if current:
            state["submission_history"].append(current)
            state["submissions"].remove(current)
            if point_id:
                remaining = [p for p in current.get("target_point_ids", points) if p != point_id]
                if remaining:
                    state["submissions"].append({**current, "target_point_ids": remaining})
        for stored in state["drafts"][:]:
            if not _pair(stored, qid, dept):
                continue
            active_draft_points = stored.get("target_point_ids", points)
            if point_id in active_draft_points:
                remainder = [pid for pid in active_draft_points if pid != point_id]
                if remainder:
                    stored["target_point_ids"] = remainder
                else:
                    state["drafts"].remove(stored)
        entry = {"question_id": qid, "department": dept, "message": data["message"],
                 "requested_by": actor, "at": now()}
        if point_id:
            entry.update(point_id=point_id, requirement_id=points[point_id]["requirement_id"], status="open",
                         report_revision=(report or {}).get("generated_revision"))
        state["requeries"].append(entry)
        _archive_report(state)
        state["stage"] = "A5.requery"
        return

    if action == "a4/submit":
        _require(draft is not None and current is None, "부서별 초안을 확인한 뒤 제출하세요.")
        reply = a4.submit_reply(draft, department=dept, submitted_by=actor, answer=data["answer"],
                                status=data["status"], evidence_ids=data["evidence_ids"])
        reply["target_point_ids"] = [point_id] if point_id else list(points)
        state["submissions"].append(reply)
        if opened:
            opened.update(status="answered", answered_at=reply["submitted_at"])
        _archive_report(state)
        state["stage"] = "A4"
        return

    _require(not current, "이미 제출된 회신은 주관 담당의 재질의 후 수정할 수 있습니다.")
    if not draft:
        selected = [points[point_id]] if point_id else list(points.values())
        sources = {r for p in selected for r in [p["requirement_id"], *p.get("source_requirement_ids", [])]}
        if not selected:
            sources.add(question["requirement_id"])
        ids = {c["chunk_id"] for r in state["requirements"] if r["requirement_id"] in sources for c in r["citations"]}
        selected, excerpts = draft_contact_context(selected, state["requirements"], state["sources"], ids)
        question = {**question, "review_points": selected, "requirement_citations": {
            r["requirement_id"]: r["citations"] for r in state["requirements"] if r["requirement_id"] in sources
        }}
        if point_id:
            question = {**question, "requirement_id": points[point_id]["requirement_id"],
                        "question": points[point_id]["text"], "review_points": selected}
        latest = opened or next((r for r in reversed(state["requeries"]) if _pair(r, qid, dept)
                                 and r.get("point_id") == point_id), None)
        if latest:
            question = {**question, "question": question["question"] + "\n주관 담당 재질의: " + latest["message"]}
        index = HistoryIndex(backend.settings.storage_root / "a-history.sqlite3")
        evidence = index.search(state["company"], state["division"], question["question"],
                                purpose="evidence", as_of=state["as_of"], codes=rfq_codes(state),
                                rfq_excerpts=tuple(c["text"] for c in excerpts if c["chunk_id"] in ids))
        comparisons = coordinate_comparisons(state["sources"], excerpts, question["question"])
        draft = a4.draft_reply(client, question=question, department=dept, rfq_chunks=excerpts, evidence=evidence,
                               comparisons=comparisons)
        draft["target_point_ids"] = [point_id] if point_id else list(points)
        if point_id:
            draft["point_id"] = point_id
        state["drafts"].append(draft)
    if not state["report"]:
        state["stage"] = "A4"


def rfq_codes(state) -> list[str]:
    """Item codes of this RFQ (part, drawing, spec numbers), taken from its own source text.

    Model-written questions often omit the part number; searching with the RFQ's codes as a
    separate ranking keeps same-item precedents and standards in reach.
    """
    return identifiers("\n".join(s["text"] for s in state.get("sources", [])))


def _apply(action, state, data, scope, actor, backend, client):
    departments = list(scope["departments"])
    if state["report"] and (state["report"].get("owner_decision") or {}).get("decision") == "approve_final":
        raise conflict("최종 승인한 RFQ입니다.")
    if action == "a2":
        _require(state["stage"] == "A1", "등록된 새 RFQ에서 A2를 시작하세요.")
        sources, warnings = collect(backend, state["intake_id"], state["drawing_ids"])
        state["sources"], state["warnings"] = sources, warnings
        pending = []
        state["requirements"] = a2.extract(client, sources, pending=pending)
        warnings.extend(pending)
        _require(bool(state["requirements"] or pending), "원문에서 검토 가능한 요구를 추출하지 못했습니다.")
        state["stage"] = "A2"
    elif action == "a2/review":
        review.resolve(state, data, actor)
        _archive_report(state)
    elif action == "a3/propose":
        _require(state["stage"] == "A2", "요구 추출을 먼저 완료하세요.")
        _require(bool(state["requirements"]), "검증된 요구가 없습니다. A2 검토 대기 항목을 확인하세요.")
        index = HistoryIndex(backend.settings.storage_root / "a-history.sqlite3")
        codes = rfq_codes(state)
        def routing(question):
            return index.search(state["company"], state["division"], question, purpose="routing",
                                as_of=state["as_of"], codes=codes)
        contacts = link_inquiry_contacts(state["requirements"], state["sources"])
        state["questions"] = a3.propose(client, state["requirements"], departments, routing, inquiry_contacts=contacts,
                                         routing_rules=index.routing_rules(state["company"], state["division"], state["as_of"]))
        state["stage"] = "A3.proposed"
    elif action == "a3/confirm":
        _require(state["stage"] == "A3.proposed", "배정 제안 단계가 필요합니다.")
        state["questions"] = a3.confirm(state["questions"], data["decisions"], departments, actor)
        state["stage"] = "A3.confirmed"
    elif action in {"a4/draft", "a4/submit", "a5/requery"}:
        _department_action(action, state, data, actor, backend, client)
    elif action == "a5":
        _require(bool(state["questions"]) and all(q["status"] == "confirmed" for q in state["questions"]),
                 "부서별 배정을 먼저 확정하세요.")
        report = a5.reconcile(client, requirements=state["requirements"], assignments=state["questions"],
                              submissions=state["submissions"])
        report["generated_revision"] = state["revision"] + 1
        if state["warnings"]:
            report.update(status="interim", owner_options=["send_interim", "wait_for_replies"],
                          source_warnings=state["warnings"])
            report["customer_draft"] += "\n일부 원문은 추가 확인 후 회신드리겠습니다."
        _archive_report(state)
        state["report"], state["stage"] = report, "A5"
    elif action == "a5/decision":
        _require(state["report"] is not None, "현재 회신으로 A5 초안을 먼저 생성하세요.")
        if data["decision"] in {"approve_final", "send_interim"}:
            _require("customer_items" in state["report"], "고객 요구별 완결성을 검토할 수 있도록 A5를 다시 실행하세요.")
        state["report"] = export.freeze_final(a5.decide_response(state["report"], actor=actor, decision=data["decision"]))
    elif action == "a5/edit":
        _require(state["report"] is not None and "customer_items" in state["report"], "A5 초안을 먼저 생성하세요.")
        _require(not state["report"].get("owner_decision"), "결정을 기록한 회신은 A5를 다시 실행한 뒤 고치세요.")
        state["report"] = export.record_edit(state["report"], text=data["customer_draft"], actor=actor)
    else:
        raise ValueError("지원하지 않는 A 파이프라인 단계입니다.")


def identity(request: Request, actor_key: str | None = Header(default=None, alias="X-A-Actor-Key")):
    config = directory()
    ssh_actor = getattr(request.state, "ssh_actor", None)
    if ssh_actor is not None:
        return config, ssh_actor
    actor = config["actor_tokens"].get(hashlib.sha256((actor_key or "").encode()).hexdigest())
    if not actor_key or not actor:
        raise ServiceError("actor_unauthorized", "담당자 인증이 필요합니다.", 401)
    return config, actor


def make_router(auth):
    errors = {401: "Bearer or actor authentication required", 403: "Actor outside authorized role",
              404: "Intake or workflow not found", 409: "Workflow state or revision conflict",
              422: "Invalid workflow input", 500: "Storage or internal error", 502: "Model call failed",
              503: "Actor directory unavailable"}
    router = APIRouter(prefix="/api/v1/rfqs/{intake_id}/a-pipeline", dependencies=auth,
                       responses={k: {"model": ErrorEnvelope, "description": v} for k, v in errors.items()})

    @router.post("", response_model=OwnerView)
    def start(intake_id: UUID, body: Start, request: Request, identity=Depends(identity)):
        config, actor = identity
        scope = _scope(config, body.company, body.division)
        _allowed(actor in scope["owners"])
        backend = request.app.state.backend
        key = str(intake_id)
        store = WorkflowStore(backend.settings.storage_root)
        ids = sorted(set(map(str, body.drawing_ids)))
        with store.lock(key):
            ssh_actor = getattr(request.state, "ssh_actor", None)
            if ssh_actor is not None:
                check_start(backend, key, body.company, body.division, ssh_actor=ssh_actor)
            existing = store.read(key)
            if existing:
                if (existing["company"], existing["division"], existing["drawing_ids"]) != (body.company, body.division, ids):
                    raise conflict("이 RFQ의 회사·사업부 또는 도면 목록이 다릅니다.")
                return _view(existing, scope, actor)
            if ssh_actor is None:
                check_start(backend, key, body.company, body.division)
            intake = backend.intake(key)
            if set(ids) - {str(d["id"]) for d in intake["documents"]}:
                raise ServiceError("invalid_drawing", "현재 RFQ에 없는 도면입니다.", 422)
            initial = {k: [] for k in ("trace", "events", "sources", "warnings", "requirements", "questions", "drafts",
                                        "submissions", "submission_history", "requeries", "previous_reports")}
            return store.create({**initial, "intake_id": key, "company": body.company, "division": body.division,
                                 "drawing_ids": ids, "as_of": intake["received_at"], "owner": actor,
                                 "revision": 0, "stage": "A1", "report": None, "updated_at": now()})

    @router.get("", response_model=OwnerView | DepartmentView)
    def read(intake_id: UUID, request: Request, identity=Depends(identity)):
        config, actor = identity
        state = WorkflowStore(request.app.state.backend.settings.storage_root).read(str(intake_id))
        if not state:
            raise ServiceError("workflow_missing", "시작된 A 파이프라인이 없습니다.", 404)
        return _view(state, _scope(config, state["company"], state["division"]), actor)

    def endpoint(action, model):
        def command(intake_id: UUID, body: model, request: Request, identity=Depends(identity)):
            config, actor = identity
            backend = request.app.state.backend
            store = WorkflowStore(backend.settings.storage_root)
            client = ModelClient()
            data = body.model_dump(exclude_unset=True)
            if isinstance(body, Submission):
                data.update(status=body.status, evidence_ids=body.evidence_ids)
            def scope_for(state):
                return _scope(config, state["company"], state["division"])
            def authorize(state):
                scope = scope_for(state)
                member = actor in scope["departments"].get(data.get("department"), [])
                if action == "a4/submit":
                    _allowed(member)
                elif action == "a4/draft":
                    _allowed(member or actor in scope["owners"])
                else:
                    _allowed(actor in scope["owners"])
            def run(state):
                try:
                    _apply(action, state, data, scope_for(state), actor, backend, client)
                except ModelError as exc:
                    raise ServiceError("model_error", str(exc), 502, action) from None
                except ValueError as exc:
                    raise ServiceError("invalid_workflow_data", str(exc), 422, action) from None
            state = store.mutate(str(intake_id), body.expected_revision, action, actor, data, authorize, run, client.trace)
            return _view(state, scope_for(state), actor)
        return command

    for action, model in (("a2", Command), ("a2/review", SourceReview), ("a3/propose", Command), ("a3/confirm", Confirmation),
                          ("a4/draft", Assigned), ("a4/submit", Submission), ("a5", Command),
                          ("a5/decision", Decision), ("a5/requery", Requery), ("a5/edit", DraftEdit)):
        router.add_api_route("/" + action, endpoint(action, model), methods=["POST"], name=action.replace("/", "_"),
                             response_model=OwnerView | DepartmentView)

    def owner_state(intake_id, request, identity):
        config, actor = identity
        state = WorkflowStore(request.app.state.backend.settings.storage_root).read(str(intake_id))
        if not state:
            raise ServiceError("workflow_missing", "시작된 A 파이프라인이 없습니다.", 404)
        _allowed(actor in _scope(config, state["company"], state["division"])["owners"])
        _require(state["report"] is not None, "A5 초안을 먼저 생성하세요.")
        return state

    @router.get("/a5/matrix", response_model=Matrix)
    def requirement_matrix(intake_id: UUID, request: Request, identity=Depends(identity)):
        """요구사항 대응표 — 고객 요구마다 원문 · 담당 · 회신 · 고객 회신 문장 · 상태."""
        state = owner_state(intake_id, request, identity)
        return {"intake_id": state["intake_id"], "revision": state["revision"], "report_status": state["report"].get("status"),
                "final": "final_reply" in state["report"], "rows": export.matrix(state)}

    @router.get("/a5/export", response_class=Response, responses={200: {
        "description": "대응표와 고객 회신 초안(최종 승인 뒤에는 고정본)",
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
    def export_reply(intake_id: UUID, request: Request, format: str = Query("xlsx", pattern="^(xlsx|docx)$"),
                     identity=Depends(identity)):
        state = owner_state(intake_id, request, identity)
        data = export.export_xlsx(state) if format == "xlsx" else export.export_docx(state)
        media = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if format == "xlsx" else
                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        name = f"rfq-{state['intake_id'][:8]}-{'final' if 'final_reply' in state['report'] else 'draft'}.{format}"
        return Response(content=data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                                 "X-Content-Type-Options": "nosniff"})

    # Reads across intakes for the screens: who the actor is, and which RFQs are the actor's work.
    overview = APIRouter(prefix="/api/v1/a-pipeline", dependencies=auth,
                         responses={k: {"model": ErrorEnvelope, "description": errors[k]} for k in (401, 422, 500, 503)})

    @overview.get("/me", response_model=Me)
    def me(identity=Depends(identity)):
        config, actor = identity
        scopes = []
        for scope in config["scopes"]:
            owner, mine = _access(scope, actor)
            if owner or mine:
                scopes.append({"company": scope["company"], "division": scope["division"], "is_owner": owner,
                               "departments": list(scope["departments"]) if owner else mine, "my_departments": mine})
        return {"actor": actor, "scopes": scopes}

    @overview.get("/workflows", response_model=Workflows)
    def workflows(request: Request, identity=Depends(identity)):
        config, actor = identity
        scopes = {(s["company"], s["division"]): s for s in config["scopes"]}
        rows = []
        for state in WorkflowStore(request.app.state.backend.settings.storage_root).read_all():
            scope = scopes.get((state["company"], state["division"]))
            row = scope and _summary(state, scope, actor)
            if row:
                rows.append(row)
        return {"workflows": sorted(rows, key=lambda r: r["updated_at"], reverse=True)}

    combined = APIRouter()
    combined.include_router(router)
    combined.include_router(overview)
    return combined
