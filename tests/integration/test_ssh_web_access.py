"""Exercise a web login through the shipped FastAPI dependencies and browser entry points."""
import hashlib
import json
import os
from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient

from optidocu.backend.app import create_app
from optidocu.backend.config import Settings
from optidocu.backend.ssh_sessions import SessionStore

ORIGIN = "http://127.0.0.1:17801"
REDEEM = "/api/v1/ssh-session/redeem"
LOGOUT = "/api/v1/ssh-session/logout"
ME = "/api/v1/a-pipeline/me"
QA = "/api/v1/qa/settings"
SERVICE = {"Authorization": "Bearer old-service-token"}


@pytest.fixture
def web(tmp_path, monkeypatch):
    directory = tmp_path / "actors.json"
    directory.write_text(json.dumps({
        "scopes": [{"company": "A", "division": "Parts", "owners": ["member", "teammate"], "departments": {}}],
        "actor_tokens": {hashlib.sha256(b"manual-key").hexdigest(): "teammate"},
    }))
    monkeypatch.setenv("OPTIDOCU_A_DIRECTORY", str(directory))
    private = tmp_path / "ssh"
    private.mkdir(mode=0o700)
    store = SessionStore(private / "sessions.sqlite")
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text("<html>Product UI</html>")
    (dist / "favicon.svg").write_text("<svg/>")
    (assets / "test.js").write_text("export default 5")
    storage = tmp_path / "product"
    settings = Settings(tmp_path, storage, f"sqlite:///{storage / 'db'}", api_token="old-service-token",
                        ssh_session_db=store.path, web_dist=dist)
    with ExitStack() as stack:
        client = stack.enter_context(TestClient(create_app(settings), base_url=ORIGIN))

        def ticket(actor="member"):
            value, fd = store.issue_connected(actor)
            stack.callback(os.close, fd)
            return value

        yield client, ticket, directory


def login(client, ticket):
    response = client.post(REDEEM, json={"ticket": ticket}, headers={"Origin": ORIGIN})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert set(response.json()) == {"token"}
    return {"Authorization": "Bearer " + response.json()["token"]}


def test_ssh_user_has_their_own_product_scope_and_no_global_service_access(web):
    client, ticket, _ = web
    original = ticket()
    headers = login(client, original)
    assert client.post(REDEEM, json={"ticket": original}).status_code == 401
    response = client.get(ME, headers=headers)
    assert response.status_code == 200
    identity = response.json()
    assert identity["actor"] == "member"
    assert identity["scopes"][0]["is_owner"] is True
    assert client.get(QA, headers=headers).status_code == 200
    mixed_identity = {**headers, "X-A-Actor-Key": "manual-key"}
    assert client.get(ME, headers=mixed_identity).status_code == 403
    assert client.get(QA, headers=mixed_identity).status_code == 403
    assert client.get(ME, headers={**SERVICE, "X-A-Actor-Key": "manual-key"}).json()["actor"] == "teammate"
    assert client.get("/api/v1/cases", headers=headers).status_code == 401
    assert client.post("/api/v1/documents", headers=headers, files={"file": ("x.txt", b"content")}).status_code == 401
    assert client.get("/api/v1/runs/10000000-0000-4000-8000-000000000000", headers=headers).status_code == 401
    assert client.post("/api/v1/documents", headers=SERVICE, files={"file": ("x.txt", b"content")}).status_code == 201


def test_membership_removal_and_logout_apply_to_active_browser_sessions(web):
    client, ticket, directory = web
    headers = login(client, ticket())
    teammate = login(client, ticket("teammate"))
    assert client.post(REDEEM, json={"ticket": ticket("unregistered")}).status_code == 403
    config = json.loads(directory.read_text())
    config["scopes"][0]["owners"].remove("member")
    directory.write_text(json.dumps(config))
    for path in (ME, QA, "/api/v1/rfqs"):
        assert client.get(path, headers=headers).status_code == 403
    assert client.post(REDEEM, json={"ticket": ticket()}).status_code == 403
    assert client.get(ME, headers=teammate).status_code == 200
    logged_out = client.post(LOGOUT, headers=teammate)
    assert logged_out.status_code == 204 and logged_out.headers["cache-control"] == "no-store"
    assert client.get(QA, headers=teammate).status_code == 401


def test_ssh_browser_binds_redeem_api_and_logout_to_loopback_origin(web):
    client, ticket, _ = web
    original = ticket()
    foreign = {"Origin": "http://different.test"}
    public = {"Host": "public.test", "X-Forwarded-Host": "127.0.0.1:17801"}
    for request_headers in (foreign, public):
        assert client.post(REDEEM, json={"ticket": original}, headers=request_headers).status_code == 403
    assert client.post(REDEEM, json={"ticket": original, "actor": "teammate"}).status_code == 422
    headers = login(client, original)
    for request_headers in (foreign, public):
        assert client.get(ME, headers={**headers, **request_headers}).status_code == 403
        assert client.post(LOGOUT, headers={**headers, **request_headers}).status_code == 403
    assert client.get(ME, headers=headers).json()["actor"] == "member"


def test_server_serves_the_product_routes_without_shadowing_the_api(web):
    client, _, _ = web
    rfq = "/rfqs/10000000-0000-4000-8000-000000000000"
    for path in ("/", "/chatbot", "/chatbot/window", "/qa", "/history", "/rfqs/new", rfq, rfq + "/review"):
        response = client.get(path)
        assert response.status_code == 200 and response.text == "<html>Product UI</html>"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"
    assert client.get("/assets/test.js").text == "export default 5"
    assert client.get("/favicon.svg").text == "<svg/>"
    assert client.get("/health").json()["status"] == "ok"
    for path in ("/api/v1/unknown", "/assets/missing.js", "/rfqs/missing", "/typo"):
        assert client.get(path).status_code == 404
    assert client.get(ME).status_code == 401
