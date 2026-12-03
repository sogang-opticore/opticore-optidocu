"""Browser login over an SSH local forward and the team's built web client."""
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from optidocu.a_pipeline.state import directory
from optidocu.backend.service import ServiceError
from optidocu.backend.ssh_sessions import SessionStore


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")


def local_browser(request: Request) -> None:
    # The browser speaks directly to its own loopback forward. Ignore forwarded host headers.
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    if request.url.hostname not in ("127.0.0.1", "localhost") or (origin and origin != "http://" + host):
        raise ServiceError("ssh_origin_denied", "개인 SSH 터널의 로컬 주소에서 접속하세요.", 403)


def check_registered(actor: str) -> None:
    for scope in directory()["scopes"]:
        if actor in scope["owners"] or any(actor in group for group in scope["departments"].values()):
            return
    raise ServiceError("actor_unauthorized", "등록된 제품 담당자 권한이 없습니다.", 403)


def install_session_routes(app: FastAPI, store: SessionStore) -> None:
    @app.post("/api/v1/ssh-session/redeem", include_in_schema=False)
    def redeem(body: Ticket, request: Request):
        local_browser(request)
        grant = store.redeem(body.ticket)
        if grant is None:
            raise ServiceError("ticket_invalid", "접속 링크가 만료됐습니다. SSH 접속 명령을 다시 실행하세요.", 401)
        actor, token = grant
        try:
            check_registered(actor)
        except ServiceError:
            store.revoke(token)
            raise
        return JSONResponse({"token": token}, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    @app.post("/api/v1/ssh-session/logout", include_in_schema=False)
    def logout(request: Request):
        local_browser(request)
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer":
            store.revoke(token)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})


def install_web(app: FastAPI, dist: Path) -> None:
    index = dist / "index.html"
    if not index.is_file():
        raise RuntimeError(f"Missing built OptiDocu web client: {index}")
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="web-assets")

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon():
        return FileResponse(dist / "favicon.svg")

    def shell():
        return FileResponse(index, headers={
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
            "X-Content-Type-Options": "nosniff",
        })

    for path in ("/", "/chatbot", "/chatbot/window", "/qa", "/history", "/rfqs/new",
                 "/rfqs/{intake_id:uuid}", "/rfqs/{intake_id:uuid}/review"):
        app.add_api_route(path, shell, methods=["GET"], include_in_schema=False)
