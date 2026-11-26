"""B 파이프라인 HTTP — POST /api/v1/qa/ask · GET /api/v1/qa/model.

권한은 A 파이프라인과 같다(Bearer + 담당자 키 X-A-Actor-Key · 조직 설정). 그 회사 · 사업부의 주관 담당이나 부서 담당만
묻는다. RFQ 를 고르면 그 담당자가 그 RFQ 에서 볼 수 있는 고객 요구까지만 근거가 된다(부서 담당은 자기 배정 범위).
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
from optidocu.a_pipeline.state import WorkflowStore, directory
from optidocu.b_pipeline.service import ask
from optidocu.backend.schemas import ErrorEnvelope
from optidocu.backend.service import ServiceError
from optidocu.llm import ModelClient, ModelError, load_config


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    company: str = Field(min_length=1)
    division: str = Field(min_length=1)
    question: str = Field(min_length=1, max_length=2000)
    rfq_id: UUID | None = None
    as_of: AwareDatetime | None = None
    department: str | None = Field(default=None, min_length=1)


class QaAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str
    status: Literal["answered", "premise_conflict", "insufficient_evidence", "evidence_only"]
    answer: str
    findings: list[dict]
    citations: list[dict]
    notice: str | None
    interpretation: dict
    retrieved: list[dict]
    dropped: list[dict]
    model: dict
    calls: list[dict]
    timing_ms: dict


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


def make_router(auth):
    errors = {401: "Bearer or actor authentication required", 403: "Actor outside the company or RFQ scope",
              404: "RFQ workflow not found", 422: "Invalid question", 500: "Storage or internal error",
              503: "Actor directory or search model unavailable"}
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

    @router.post("/ask", response_model=QaAnswer)
    def question(body: Ask, request: Request, identity=Depends(identity)):
        config, actor = identity
        scope = a_api._scope(config, body.company, body.division)
        owner, mine = a_api._access(scope, actor)
        a_api._allowed(owner or bool(mine))
        if body.department is not None and body.department not in scope["departments"]:
            raise ServiceError("unknown_department", "이 사업부에 없는 부서입니다.", 422)
        backend = request.app.state.backend
        view = None
        if body.rfq_id is not None:
            state = WorkflowStore(backend.settings.storage_root).read(str(body.rfq_id))
            if not state:
                raise ServiceError("workflow_missing", "시작된 A 파이프라인이 없습니다.", 404)
            if (state["company"], state["division"]) != (body.company, body.division):
                raise ServiceError("scope_denied", "다른 회사 · 사업부의 RFQ 입니다.", 403)
            view = {**a_api._view(state, scope, actor), "as_of": state.get("as_of", "")}
        names = [body.company, body.division, *scope["departments"]]
        index = HistoryIndex(backend.settings.storage_root / "a-history.sqlite3")
        client = _client()
        try:
            result = ask(question=body.question, company=body.company, division=body.division, index=index,
                         client=client, now=datetime.now(timezone.utc), names=names, as_of=body.as_of,
                         department=body.department, rfq_view=view)
        except ValueError as exc:
            if "E5" in str(exc) or "Embedding" in str(exc):
                raise ServiceError("search_unavailable", "검색 모델(E5)을 쓸 수 없습니다.", 503) from None
            raise ServiceError("invalid_question", str(exc), 422) from None
        calls = [{k: t.get(k) for k in ("stage", "provider", "model", "status", "duration_ms", "usage")}
                 for t in result.pop("trace")]
        return {**result, "calls": calls}

    return router
