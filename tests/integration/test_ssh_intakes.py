"""Personal SSH sessions can start and read only their tenant's RFQ originals."""
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient

from optidocu.backend.app import create_app
from optidocu.backend.config import Settings
from optidocu.backend.ssh_sessions import SessionStore


URL = "/api/v1/rfqs"
CONTENT = b"# RFQ\nConfirm the quantity.\n"
A = {"company": "A", "division": "Parts"}
B = {"company": "B", "division": "Parts"}


@pytest.fixture
def team(tmp_path, monkeypatch):
    actors = ("first", "second", "shared", "other", "department")
    directory = tmp_path / "directory.json"
    directory.write_text(json.dumps({
        "scopes": [{**A, "owners": ["first", "second", "shared"], "departments": {"Sales": ["department"]}},
                   {**B, "owners": ["other", "shared"], "departments": {}}],
        "actor_tokens": {hashlib.sha256(name.encode()).hexdigest(): name for name in actors},
    }))
    monkeypatch.setenv("OPTIDOCU_A_DIRECTORY", str(directory))
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    store = SessionStore(private / "sessions.sqlite")
    root = tmp_path / "storage"
    settings = Settings(tmp_path, root, f"sqlite:///{root / 'product.sqlite'}",
                        api_token="test-service-credential", ssh_session_db=store.path)
    with ExitStack() as stack:
        client = stack.enter_context(TestClient(create_app(settings), base_url="http://127.0.0.1:18765"))
        headers = {}
        for actor in actors:
            ticket, lease = store.issue_connected(actor)
            stack.callback(os.close, lease)
            response = client.post("/api/v1/ssh-session/redeem", json={"ticket": ticket})
            assert response.status_code == 200, response.text
            headers[actor] = {"Authorization": "Bearer " + response.json()["token"]}
        yield client, headers, directory


def manual(actor):
    return {"Authorization": "Bearer test-service-credential", "X-A-Actor-Key": actor}


def upload(client, headers, **fields):
    return client.post(URL, files={"rfq": ("request.md", CONTENT, "text/markdown")},
                       data=fields, headers=headers)


def listed(client, headers, limit=50):
    response = client.get(URL, params={"limit": limit}, headers=headers)
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["intakes"]]


def test_upload_scope_is_shared_by_current_owners_and_retained_across_retries(team):
    client, auth, directory = team
    response = upload(client, auth["first"])
    assert response.status_code == 201, response.text
    intake = response.json()
    assert (intake["company"], intake["division"]) == ("A", "Parts")
    url = f"{URL}/{intake['id']}"
    document = url + "/documents/" + intake["documents"][0]["id"]
    assert client.get(document, headers=auth["second"]).content == CONTENT
    assert client.get(url + "/chunks", headers=auth["second"]).status_code == 200
    for actor in ("department", "other"):
        assert listed(client, auth[actor]) == []
        for source in (url, url + "/chunks", document, document + "/rendered",
                       document + "/drawing", document + "/drawing.png"):
            assert client.get(source, headers=auth[actor]).status_code == 403
    assert listed(client, auth["second"]) == [intake["id"]]
    for credential in (manual("other"), auth["other"], auth["shared"]):
        assert client.post(url + "/a-pipeline", headers=credential, json=B).status_code == 403
    for actor in ("first", "second"):
        state = client.post(url + "/a-pipeline", headers=auth[actor], json=A)
        assert state.status_code == 200, state.text
        assert state.json()["owner"] == "first"
    config = json.loads(directory.read_text())
    config["scopes"][0]["owners"].remove("second")
    config["scopes"][1]["owners"].append("second")
    directory.write_text(json.dumps(config))
    assert listed(client, auth["second"]) == []
    assert client.get(document, headers=auth["second"]).status_code == 403


def test_legacy_unassigned_rfqs_need_existing_workflow_to_be_visible(team):
    client, auth, _ = team
    known = upload(client, manual("first")).json()
    assert known["company"] is None
    url = f"{URL}/{known['id']}"
    assert client.get(url, headers=auth["first"]).status_code == 403
    assert client.post(url + "/a-pipeline", headers=auth["first"], json=A).status_code == 403
    assert client.post(url + "/a-pipeline", headers=manual("first"), json=A).status_code == 200
    assert client.post(url + "/a-pipeline", headers=auth["second"], json=A).status_code == 200
    assert client.get(url, headers=auth["second"]).status_code == 200
    assert client.get(url, headers=auth["other"]).status_code == 403
    # The limit applies to visible intakes even when newer records are unassigned or foreign.
    upload(client, manual("first")).raise_for_status()
    upload(client, auth["other"]).raise_for_status()
    assert listed(client, auth["first"], limit=1) == [known["id"]]
    assert len(listed(client, manual("first"))) == 3


def test_multiple_scopes_require_explicit_selection_and_parallel_uploads_keep_ownership(team):
    client, auth, _ = team
    assert upload(client, auth["shared"]).status_code == 422
    assert upload(client, auth["shared"], company="B").status_code == 422
    assert upload(client, auth["first"], **B).status_code == 403
    assert upload(client, auth["department"], **A).status_code == 403
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda scope: upload(client, auth["shared"], **scope), (A, B, B, A)))
    for response in responses:
        assert response.status_code == 201, response.text
    created = [response.json() for response in responses]
    assert len({intake["id"] for intake in created}) == 4
    for actor, scope in (("first", A), ("other", B)):
        expected = {row["id"] for row in created if row["company"] == scope["company"]}
        assert set(listed(client, auth[actor])) == expected
