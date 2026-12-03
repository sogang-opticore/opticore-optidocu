"""FastAPI adapter. Analysis is executed by `python -m optidocu.backend worker`."""
from __future__ import annotations

import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from urllib.parse import quote
from uuid import UUID

from fastapi import Depends, FastAPI, File, Form, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from starlette.exceptions import HTTPException

from optidocu.a_pipeline.api import make_router
from optidocu.b_pipeline.api import make_router as make_qa_router
from optidocu.b_pipeline.history_api import make_router as make_history_router
from optidocu.backend import ssh_intakes, ssh_web
from optidocu.backend.config import Settings
from optidocu.backend.db import make_engine, migrate, session_factory
from optidocu.backend.inputs import InputError
from optidocu.backend.schemas import (
    CasesResponse,
    CreateRun,
    DocumentResponse,
    ErrorEnvelope,
    HealthResponse,
    IntakeChunksResponse,
    IntakeDrawingResponse,
    ResultResponse,
    ReviewResponse,
    RfqIntakeResponse,
    RfqIntakesResponse,
    RunDetailResponse,
    RunDocumentsResponse,
    RunResponse,
    SaveReview,
    UpdateIntake,
)
from optidocu.backend.service import Backend, ServiceError
from optidocu.backend.ssh_sessions import SessionStore
from optidocu.backend.storage import StorageError


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.storage_root.mkdir(parents=True, exist_ok=True)
        engine = make_engine(settings.database_url)
        try:
            if engine.url.get_backend_name() == "sqlite" and engine.url.database in (None, "", ":memory:"):
                with engine.begin() as connection:
                    migrate(settings.database_url, connection=connection)
            else:
                migrate(settings.database_url)
            app.state.backend = Backend(settings, session_factory(engine))
            app.state.engine = engine
            yield
        finally:
            engine.dispose()

    bearer = HTTPBearer(auto_error=False, scheme_name="ApiBearerToken")

    def authenticate(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if settings.api_token:
            if credentials is None or not secrets.compare_digest(credentials.credentials.encode(), settings.api_token.encode()):
                raise ServiceError("unauthorized", "API 인증이 필요합니다.", 401)

    # Global operational routes still require the original service credential.
    ssh_store = SessionStore(settings.ssh_session_db) if settings.ssh_session_db else None
    if not settings.api_token and ssh_store is not None:
        raise ValueError("SSH web login requires an API token for existing operational endpoints.")

    def authenticate_product(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if ssh_store is not None and credentials is not None:
            actor = ssh_store.verify(credentials.credentials)
            if actor is not None:
                ssh_web.local_browser(request)
                ssh_web.check_registered(actor)
                if request.headers.get("X-A-Actor-Key"):
                    raise ServiceError("conflicting_identity", "SSH 로그인에서는 담당자 키를 함께 보낼 수 없습니다.", 403)
                request.state.ssh_actor = actor
                return
        authenticate(credentials)

    app = FastAPI(title="OptiDocu Backend", version="0.1.0", lifespan=lifespan,
                  description="개발 패킷 실행 및 업로드 RFQ의 회사별 A 파이프라인 API.")
    if settings.cors_origins:
        # Credentials travel in headers, not cookies; downloads expose their filename to the page.
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins),
                           allow_methods=["GET", "POST", "PATCH"],
                           allow_headers=["Authorization", "Content-Type", "X-A-Actor-Key"],
                           expose_headers=["Content-Disposition", "ETag"])

    def backend(request: Request) -> Backend:
        return request.app.state.backend

    def error_response(code, message, status, stage=None):
        return JSONResponse(status_code=status, content={"error": {"code": code, "stage": stage, "message": message}})

    @app.exception_handler(ServiceError)
    async def service_error(_request, exc):
        return error_response(exc.code, exc.message, exc.status, exc.stage)

    @app.exception_handler(InputError)
    async def input_error(_request, exc):
        return error_response(exc.code, "개발 입력의 식별·경로·해시·시점 검증에 실패했습니다.", 422, "input")

    @app.exception_handler(StorageError)
    async def storage_error(_request, exc):
        return error_response(exc.code, "파일 저장 또는 무결성 검증에 실패했습니다.", 500, "storage")

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _exc):
        return error_response("invalid_request", "요청 형식이나 값이 올바르지 않습니다.", 422)

    @app.exception_handler(HTTPException)
    async def http_error(_request, exc):
        return error_response("http_error", "요청한 경로 또는 동작을 사용할 수 없습니다.", exc.status_code)

    @app.exception_handler(Exception)
    async def unexpected_error(_request, _exc):
        return error_response("internal_error", "서버 처리 중 오류가 발생했습니다.", 500)

    def download(doc: dict, data: bytes) -> Response:
        # Serve source bytes as downloads; SVG/HTML inputs are never executable inline content.
        return Response(content=data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(doc['filename'])}",
                                 "X-Content-Type-Options": "nosniff", "ETag": f'"{doc["sha256"]}"'})

    def downloadable(description: str):
        return {200: {"description": description,
                      "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}}

    def errors(*statuses: int):
        descriptions = {
            400: "Invalid operation or empty upload",
            401: "Bearer authentication required",
            404: "Run or allowed document not found",
            409: "Execution state, input snapshot, or review revision conflict",
            413: "Upload size limit exceeded",
            415: "Unsupported file type or file content that does not match its extension",
            422: "Request validation or development input validation failed",
            500: "Storage, database, or internal processing failure",
        }
        return {status: {"model": ErrorEnvelope, "description": descriptions[status]} for status in statuses}

    @app.get("/health", response_model=HealthResponse, responses=errors(500))
    def health(request: Request):
        with request.app.state.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "mode": "stub"}

    # With no configured token the local API remains public, and OpenAPI also
    # advertises public operations instead of implying a required credential.
    auth = [Depends(authenticate)] if settings.api_token else []

    product_auth = [Depends(authenticate_product)] if ssh_store else auth

    def authorize_source(intake_id: UUID, request: Request, service: Backend = Depends(backend)):
        if actor := getattr(request.state, "ssh_actor", None):
            ssh_intakes.require_source(service, actor, str(intake_id))

    source_auth = [*product_auth, Depends(authorize_source)] if ssh_store else auth

    @app.get("/api/v1/cases", dependencies=auth, response_model=CasesResponse, responses=errors(401, 422, 500))
    def cases(service: Backend = Depends(backend)):
        return {"cases": service.inputs.list_development_cases()}

    @app.post("/api/v1/documents", status_code=201, dependencies=auth, response_model=DocumentResponse,
              responses=errors(400, 401, 413, 422, 500))
    async def upload(file: UploadFile = File(...), service: Backend = Depends(backend)):
        try:
            data = await file.read(settings.max_upload_bytes + 1)
            return service.upload(file.filename or "document.bin", data, file.content_type)
        finally:
            await file.close()

    @app.post("/api/v1/rfqs", status_code=201, dependencies=product_auth, response_model=RfqIntakeResponse,
              responses=errors(400, 401, 413, 415, 422, 500))
    async def create_intake(request: Request, rfq: UploadFile = File(..., description="RFQ 본문 파일"),
                            attachments: list[UploadFile] | None = File(None, description="첨부 파일(여러 개)"),
                            customer: str | None = Form(None, max_length=128),
                            customer_request_id: str | None = Form(None, max_length=128),
                            customer_request_rev: str | None = Form(None, max_length=32),
                            received_at: datetime | None = Form(None, description="RFQ 수신 시각(시간대 포함, 없으면 업로드 시각)"),
                            reply_due_at: datetime | None = Form(None, description="고객 회신 기한(시간대 포함, 없으면 비워 둔다)"),
                            note: str = Form("", max_length=10_000),
                            company: str | None = Form(None, max_length=256),
                            division: str | None = Form(None, max_length=256),
                            service: Backend = Depends(backend)):
        actor = getattr(request.state, "ssh_actor", None)
        uploads = [rfq, *(attachments or [])]
        try:
            scope = ssh_intakes.owner_scope(actor, company, division) if actor else None
            files, total = [], 0
            for upload in uploads:
                data = await upload.read(settings.max_upload_bytes + 1)
                total += len(data)
                # Stop reading once the combined size is over, instead of buffering every file first.
                if total > settings.max_intake_bytes:
                    raise ServiceError("intake_too_large", "한 접수의 전체 파일 크기 제한을 초과했습니다.", 413)
                files.append((upload.filename or "document.bin", data))
            return service.create_intake(files, customer=customer, customer_request_id=customer_request_id,
                                         customer_request_rev=customer_request_rev, received_at=received_at, note=note,
                                         scope=scope, reply_due_at=reply_due_at)
        finally:
            for upload in uploads:
                await upload.close()

    @app.get("/api/v1/rfqs", dependencies=product_auth, response_model=RfqIntakesResponse, responses=errors(401, 422, 500))
    def intakes(request: Request, limit: int = Query(50, ge=1, le=200), service: Backend = Depends(backend)):
        if actor := getattr(request.state, "ssh_actor", None):
            return {"intakes": ssh_intakes.visible_intakes(service, actor, limit)}
        return {"intakes": service.intakes(limit)}

    @app.get("/api/v1/rfqs/{intake_id}", dependencies=source_auth, response_model=RfqIntakeResponse,
             responses=errors(401, 404, 422, 500))
    def intake(intake_id: UUID, service: Backend = Depends(backend)):
        return service.intake(str(intake_id))

    @app.patch("/api/v1/rfqs/{intake_id}", dependencies=source_auth, response_model=RfqIntakeResponse,
               responses=errors(401, 404, 422, 500))
    def update_intake(intake_id: UUID, body: UpdateIntake, service: Backend = Depends(backend)):
        """접수한 RFQ 의 고객 회신 기한을 적거나 고치거나 지운다(null). 원문 · 분석 상태는 바뀌지 않는다."""
        return service.set_reply_due(str(intake_id), body.reply_due_at)

    @app.get("/api/v1/rfqs/{intake_id}/documents/{document_id}", dependencies=source_auth, response_class=Response,
             responses={**errors(401, 404, 422, 500), **downloadable("Immutable source bytes uploaded with this intake")})
    def intake_original(intake_id: UUID, document_id: UUID, service: Backend = Depends(backend)):
        return download(*service.intake_original(str(intake_id), str(document_id)))

    @app.get("/api/v1/rfqs/{intake_id}/chunks", dependencies=source_auth, response_model=IntakeChunksResponse,
             responses=errors(401, 404, 422, 500))
    def intake_chunks(intake_id: UUID, service: Backend = Depends(backend)):
        return service.intake_chunks(str(intake_id))

    @app.get("/api/v1/rfqs/{intake_id}/documents/{document_id}/rendered", dependencies=source_auth,
             response_class=Response, responses={**errors(401, 404, 409, 422, 500), 200: {
                 "description": "Text that chunk line ranges point into: the Markdown, or the PDF/Excel rendition",
                 "content": {"text/plain": {"schema": {"type": "string"}}}}})
    def intake_rendered(intake_id: UUID, document_id: UUID, service: Backend = Depends(backend)):
        return PlainTextResponse(service.intake_rendered(str(intake_id), str(document_id)),
                                 headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/api/v1/rfqs/{intake_id}/documents/{document_id}/drawing", dependencies=source_auth,
             response_model=IntakeDrawingResponse, responses=errors(401, 404, 409, 422, 500))
    def intake_drawing(intake_id: UUID, document_id: UUID, service: Backend = Depends(backend)):
        return service.intake_drawing(str(intake_id), str(document_id))[0]

    @app.get("/api/v1/rfqs/{intake_id}/documents/{document_id}/drawing.png", dependencies=source_auth,
             response_class=Response, responses={**errors(401, 404, 409, 422, 500), 200: {
                 "description": "PNG preview of an SVG drawing (external resources are never fetched)",
                 "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}}})
    def intake_drawing_png(intake_id: UUID, document_id: UUID, service: Backend = Depends(backend)):
        meta, png = service.intake_drawing(str(intake_id), str(document_id))
        return Response(content=png, media_type="image/png",
                        headers={"X-Content-Type-Options": "nosniff", "ETag": f'"{meta["png_sha256"]}"',
                                 "X-Source-SHA256": meta["source_sha256"]})

    @app.post("/api/v1/runs", status_code=202, dependencies=auth, response_model=RunResponse,
              responses=errors(400, 401, 404, 409, 422, 500))
    def create_run(body: CreateRun, service: Backend = Depends(backend)):
        return service.create_run(body)

    @app.get("/api/v1/runs/{run_id}", dependencies=auth, response_model=RunDetailResponse,
             responses=errors(401, 404, 422, 500))
    def get_run(run_id: UUID, service: Backend = Depends(backend)):
        return service.get_run(str(run_id))

    @app.get("/api/v1/runs/{run_id}/result", dependencies=auth, response_model=ResultResponse,
             responses=errors(401, 404, 409, 422, 500))
    def result(run_id: UUID, service: Backend = Depends(backend)):
        return service.result(str(run_id))

    @app.get("/api/v1/runs/{run_id}/documents", dependencies=auth, response_model=RunDocumentsResponse,
             responses=errors(401, 404, 422, 500))
    def documents(run_id: UUID, service: Backend = Depends(backend)):
        return {"documents": service.documents(str(run_id))}

    @app.get("/api/v1/runs/{run_id}/documents/{document_id}", dependencies=auth, response_class=Response,
             responses={**errors(401, 404, 422, 500), **downloadable("Immutable source bytes allowed for this run")})
    def original(run_id: UUID, document_id: UUID, service: Backend = Depends(backend)):
        return download(*service.original(str(run_id), str(document_id)))

    @app.get("/api/v1/runs/{run_id}/review", dependencies=auth, response_model=ReviewResponse,
             responses=errors(401, 404, 422, 500))
    def review(run_id: UUID, service: Backend = Depends(backend)):
        return service.review(str(run_id))

    @app.patch("/api/v1/runs/{run_id}/review", dependencies=auth, response_model=ReviewResponse,
               responses=errors(401, 404, 409, 422, 500))
    def save_review(run_id: UUID, body: SaveReview, service: Backend = Depends(backend)):
        return service.save_review(str(run_id), body)

    app.include_router(make_router(product_auth))
    app.include_router(make_qa_router(product_auth))
    app.include_router(make_history_router(product_auth))
    if ssh_store is not None:
        ssh_web.install_session_routes(app, ssh_store)
    if settings.web_dist is not None:
        ssh_web.install_web(app, settings.web_dist)
    return app
