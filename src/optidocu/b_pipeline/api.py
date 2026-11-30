"""B 파이프라인 HTTP — POST /api/v1/qa/ask · POST /api/v1/qa/retrieve · GET /api/v1/qa/model · GET /api/v1/qa/settings.

권한은 A 파이프라인과 같다(Bearer + 담당자 키 X-A-Actor-Key · 조직 설정). 그 회사 · 사업부의 주관 담당이나 부서 담당만
묻는다. 검색 범위(scope)는 history(과거 업무 이력) · rfq(현재 RFQ) · both(둘 다) — RFQ 를 고르지 않으면 history 뿐이다.
현재 RFQ 는 주관 담당에게 그 RFQ 의 원문 전체, 부서 담당에게는 자기에게 배정된 고객 요구가 인용한 원문 조각만 근거가 된다.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import replace
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from optidocu.a_pipeline import api as a_api
from optidocu.a_pipeline.history import HistoryIndex
from optidocu.a_pipeline.sources import collect
from optidocu.a_pipeline.state import WorkflowStore, directory
from optidocu.b_pipeline.interpret import content_terms, interpret
from optidocu.b_pipeline.retrievers import citation_sources
from optidocu.b_pipeline.service import _retrieved, ask, resolve_scope, retrieve
from optidocu.b_pipeline.settings import SCOPE_LABEL, load_settings, merge
from optidocu.b_pipeline.vectors import VectorCache
from optidocu.backend.schemas import ErrorEnvelope
from optidocu.backend.service import ServiceError
from optidocu.llm import ModelClient, ModelError, load_config

Scope = Literal["history", "rfq", "both"]


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    company: str = Field(min_length=1)
    division: str = Field(min_length=1)
    question: str = Field(min_length=1, max_length=2000)
    rfq_id: UUID | None = None
    scope: Scope | None = Field(default=None, description="검색 범위 — history(과거 업무 이력) · rfq(현재 RFQ) · both. "
                                "비우면 RFQ 가 없을 때 history, 있을 때 서버 설정의 default_scope")
    as_of: AwareDatetime | None = None
    department: str | None = Field(default=None, min_length=1)


class Retrieve(Ask):
    params: dict | None = Field(default=None, description="이 호출에만 쓰는 검색 파라미터 — 설정과 같은 꼴"
                                '({"history": {"top_k": 5, "rrf_k": 60, ...}, "rfq": {...}, "both": {...}})')


class QaAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str
    scope: Scope
    scope_label: str
    status: Literal["answered", "premise_conflict", "insufficient_evidence", "evidence_only"]
    answer: str
    findings: list[dict]
    citations: list[dict]
    key_citation: dict | None
    notice: str | None
    interpretation: dict
    retrieved: list[dict]
    retrieval: dict
    dropped: list[dict]
    model: dict
    calls: list[dict]
    timing_ms: dict


class QaRetrieved(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str
    scope: Scope
    scope_label: str
    interpretation: dict
    retrieval: dict
    chunks: list[dict]


class QaSettingsView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scopes: dict
    history: dict
    rfq: dict
    both: dict
    default_scope: Scope
    max_sentences: int
    mixed_seats: int
    budget_chars: int
    selector: str
    mixed_queries: str


class ModelInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str
    model: str
    host: str
    json_mode: str
    key_configured: bool
    external: bool


def _client() -> ModelClient:
    try:
        config = load_config()
    except ModelError:
        return ModelClient()                      # 설정 오류는 부를 때 알린다 → 근거만 표시
    timeout = float(os.getenv("OPTIDOCU_QA_TIMEOUT") or config.timeout)
    return ModelClient(replace(config, timeout=timeout))


def _settings(overrides: dict | None = None):
    try:
        settings = load_settings()
        return merge(settings, overrides, source="params") if overrides else settings
    except ValueError as exc:
        status = 422 if overrides else 503
        raise ServiceError("invalid_retrieval_settings", str(exc), status) from None


def rfq_sources(backend, state: dict, view: dict, owner: bool) -> list[dict]:
    """이 담당자가 볼 수 있는 현재 RFQ 원문 조각.

    A2 가 남긴 원문 조각(state.sources)이 있으면 그것, 없으면(A2 전) 접수 파일에서 같은 방식으로 읽는다. 부서 담당은
    자기에게 배정된 고객 요구가 인용한 조각만 본다(A 화면에서 보이는 범위와 같다). 원문 조각을 읽을 수 없는 옛 상태는
    고객 요구에 달린 인용 글을 조각으로 쓴다.
    """
    sources = state.get("sources") or []
    if not sources:
        try:
            sources, _ = collect(backend, state["intake_id"], state.get("drawing_ids") or [])
        except (ServiceError, ValueError, KeyError, OSError):
            sources = []
    if not owner:
        allowed = {c.get("chunk_id") for r in view.get("requirements", []) for c in r.get("citations", [])}
        sources = [s for s in sources if s["chunk_id"] in allowed]
    return sources or citation_sources(view)


def make_router(auth):
    errors = {401: "Bearer or actor authentication required", 403: "Actor outside the company or RFQ scope",
              404: "RFQ workflow not found", 422: "Invalid question or search scope", 500: "Storage or internal error",
              503: "Actor directory, search model or retrieval settings unavailable"}
    router = APIRouter(prefix="/api/v1/qa", dependencies=auth,
                       responses={k: {"model": ErrorEnvelope, "description": v} for k, v in errors.items()})

    def identity(actor_key: str | None = Header(default=None, alias="X-A-Actor-Key")):
        config = directory()
        actor = config["actor_tokens"].get(hashlib.sha256((actor_key or "").encode()).hexdigest())
        if not actor_key or not actor:
            raise ServiceError("actor_unauthorized", "담당자 인증이 필요합니다.", 401)
        return config, actor

    @router.get("/model", response_model=ModelInfo)
    def model(identity=Depends(identity)):
        """지금 답을 만드는 모델 — 자가 모델인지 외부 API 인지(키 값은 내보내지 않는다)."""
        client = _client()
        return {**client.config.describe(), "external": client.config.external}

    @router.get("/settings", response_model=QaSettingsView)
    def settings(identity=Depends(identity)):
        """지금 서버가 쓰는 검색 범위 기본값과 검색기 파라미터(설정 파일 · 환경 변수를 읽은 결과)."""
        return {"scopes": SCOPE_LABEL, **_settings().describe()}

    def context(body: Ask, request: Request, identity):
        """권한 · 범위를 확인하고 (조직 범위, 색인, 현재 RFQ, 이름 목록, 검색 범위)를 돌려준다."""
        config, actor = identity
        scope = a_api._scope(config, body.company, body.division)
        owner, mine = a_api._access(scope, actor)
        a_api._allowed(owner or bool(mine))
        if body.department is not None and body.department not in scope["departments"]:
            raise ServiceError("unknown_department", "이 사업부에 없는 부서입니다.", 422)
        if body.scope in ("rfq", "both") and body.rfq_id is None:
            raise ServiceError("scope_requires_rfq", "현재 RFQ 를 검색 범위에 넣으려면 RFQ 를 골라야 합니다.", 422)
        backend = request.app.state.backend
        rfq = None
        if body.rfq_id is not None:
            state = WorkflowStore(backend.settings.storage_root).read(str(body.rfq_id))
            if not state:
                raise ServiceError("workflow_missing", "시작된 A 파이프라인이 없습니다.", 404)
            if (state["company"], state["division"]) != (body.company, body.division):
                raise ServiceError("scope_denied", "다른 회사 · 사업부의 RFQ 입니다.", 403)
            view = a_api._view(state, scope, actor)
            rfq = {"intake_id": state["intake_id"], "as_of": state.get("as_of", ""),
                   "sources": rfq_sources(backend, state, view, owner)}
        names = [body.company, body.division, *scope["departments"]]
        index = HistoryIndex(backend.settings.storage_root / "a-history.sqlite3")
        return index, rfq, names, backend.settings.storage_root / "b-qa-vectors.sqlite3"

    def search_error(exc: ValueError):
        if "E5" in str(exc) or "Embedding" in str(exc):
            return ServiceError("search_unavailable", "검색 모델(E5)을 쓸 수 없습니다.", 503)
        return ServiceError("invalid_question", str(exc), 422)

    @router.post("/ask", response_model=QaAnswer)
    def question(body: Ask, request: Request, identity=Depends(identity)):
        index, rfq, names, vectors = context(body, request, identity)
        settings = _settings()
        client = _client()
        try:
            result = ask(question=body.question, company=body.company, division=body.division, index=index,
                         client=client, now=datetime.now(timezone.utc), names=names, as_of=body.as_of,
                         department=body.department, rfq=rfq, scope=body.scope, settings=settings,
                         cache=VectorCache(vectors, index._model()) if rfq or settings.history.regrouped else None)
        except ValueError as exc:
            raise search_error(exc) from None
        calls = [{k: t.get(k) for k in ("stage", "provider", "model", "status", "duration_ms", "usage")}
                 for t in result.pop("trace")]
        return {**result, "calls": calls}

    @router.post("/retrieve", response_model=QaRetrieved)
    def search(body: Retrieve, request: Request, identity=Depends(identity)):
        """검색만 한다(모델을 부르지 않는다) — 검색기 튜닝 · 평가용. params 로 이 호출의 파라미터를 바꿔 볼 수 있다."""
        index, rfq, _, vectors = context(body, request, identity)
        settings = _settings(body.params)
        try:
            scope = resolve_scope(body.scope, rfq is not None, settings)
            reading = interpret(body.question, now=datetime.now(timezone.utc), as_of=body.as_of,
                                department=body.department, rfq_id=(rfq or {}).get("intake_id"), scope=scope)
            lexical = content_terms(reading.question) | set(reading.codes)
            found = retrieve(query=reading.question, reading=reading, lexical=lexical, company=body.company,
                             division=body.division, index=index, scope=scope, rfq=rfq, department=body.department,
                             settings=settings, cache=VectorCache(vectors, index._model()))
        except ValueError as exc:
            raise search_error(exc) from None
        chunks = []
        for hit, row in zip([*found["rfq"], *found["history"]], _retrieved([*found["rfq"], *found["history"]])):
            chunks.append({**row, "text": hit["text"], "bm25": hit.get("bm25"), "salient": hit.get("salient", []),
                           "code_match": hit.get("code_match", []),
                           "members": [{"evidence_id": m["evidence_id"], "chunk_id": m.get("chunk_id", ""),
                                        "document_id": m.get("document_id", ""), "doc_id": m.get("doc_id", ""),
                                        "revision": m.get("revision", ""), "case_id": m.get("case_id", ""),
                                        "place": m.get("place", ""), "text": m["text"]} for m in hit["members"]]})
        return {"question": reading.question, "scope": scope, "scope_label": SCOPE_LABEL[scope],
                "interpretation": reading.model_dump(), "retrieval": {"scope": scope, **settings.describe()},
                "chunks": chunks}

    return router
