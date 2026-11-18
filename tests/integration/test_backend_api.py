"""HTTP → durable queue → independent worker → immutable result integration."""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, update

from optidocu.backend.app import create_app
from optidocu.backend.config import Settings
from optidocu.backend.db import Run
from optidocu.backend.service import Backend
from optidocu.pipeline.runner import Stage

BASE = "datasets/automotive-rfq"
MANIFESTS = BASE + "/manifests"
DATA = "# 시험 RFQ\n\n문서번호: TEST-RFQ\n개정: 1.0\n\n## 요청\n\n시험용 요구사항을 검토하세요.\n".encode()


def write(root, relative, data):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"path": relative, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def write_json(root, relative, value):
    return write(root, relative, json.dumps(value, ensure_ascii=False).encode())


def fixture_dataset(root, duplicate_bytes=False):
    registry = write_json(root, MANIFESTS + "/document-registry.json", {"documents": []})
    docs = []
    for i in range(2 if duplicate_bytes else 1):
        source = write(root, f"{BASE}/rfqs/D01/{i}/request.md", DATA)
        docs.append({"world_id": "SCN-D01", "doc_id": f"TEST-RFQ-{i}", "doc_revision": "1.0",
                     "path": source["path"], "sha256": source["sha256"],
                     "available_at": "2025-10-01T08:00:00+09:00", "effective_from": None, "effective_until": None})
    states = []
    for day, stage in enumerate(("intake", "collection", "pre_submission"), 1):
        identity = {"world_id": "SCN-D01", "request_id": "REQ-DEMO", "request_rev": "01", "stage": stage,
                    "as_of": f"2025-10-0{day}T09:00:00+09:00"}
        allow = write_json(root, f"{MANIFESTS}/runtime-inputs/D01/{stage}.json",
                           {"schema_version": "FORMS-LINK-1.1", "dataset_version": "DEMO-r1", **identity,
                            "registry": registry, "documents": docs})
        packet = write_json(root, f"{MANIFESTS}/packets/D01/{stage}.json",
                            {"packet_id": f"D01-{stage}", "purpose": "test", "task": "test",
                             "read_rule": "Only this allowlist", **identity, "source_allowlist": allow, "documents": docs})
        states.append({"case_key": "D01", "split": "development", **identity, "packet": packet,
                       "source_allowlist": allow, "document_count": len(docs)})
    write_json(root, MANIFESTS + "/stage-input-index.json", {"dataset_version": "DEMO-r1", "states": states})
    return docs


@pytest.fixture
def configured(tmp_path):
    root = (tmp_path / "repo").resolve()
    root.mkdir()
    docs = fixture_dataset(root)
    storage = (tmp_path / "storage").resolve()
    settings = Settings(root, storage, f"sqlite:///{storage / 'state.sqlite3'}")
    return settings, docs


@pytest.fixture
def client(configured):
    with TestClient(create_app(configured[0])) as c:
        yield c


def enqueue(client, **kwargs):
    response = client.post("/api/v1/runs", json={"case_key": "D01", **kwargs})
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    return response.json()["id"]


def run_worker(settings):
    env = {**os.environ, "OPTIDOCU_REPOSITORY_ROOT": str(settings.repository_root),
           "OPTIDOCU_STORAGE_ROOT": str(settings.storage_root), "OPTIDOCU_DATABASE_URL": settings.database_url}
    return subprocess.run([sys.executable, "-m", "optidocu.backend", "worker", "--once"],
                          env=env, text=True, capture_output=True, timeout=60, check=True)


def test_upload_worker_result_and_reopen(configured, client):
    upload = client.post("/api/v1/documents", files={"file": ("../../rfq.md", DATA, "text/markdown")})
    assert upload.status_code == 201
    assert upload.json()["filename"] == "rfq.md"
    run_id = enqueue(client, upload_ids=[upload.json()["id"]])
    assert client.get(f"/api/v1/runs/{run_id}/result").status_code == 409
    completed = run_worker(configured[0])
    assert json.loads(completed.stdout.strip().splitlines()[-1])["status"] == "succeeded", completed.stderr
    status = client.get(f"/api/v1/runs/{run_id}").json()
    assert status["status"] == "succeeded"
    assert [s["name"] for s in status["steps"]] == ["extraction", "retrieval", "assessment", "draft", "validation"]
    assert all(s["status"] == "succeeded" for s in status["steps"])
    for left, right in zip(status["steps"], status["steps"][1:]):
        assert left["output_sha256"] == right["input_sha256"]
    original_result = client.get(f"/api/v1/runs/{run_id}/result").json()
    assert original_result["mode"] == "stub"
    assert "STUB" in json.dumps(original_result)
    with TestClient(create_app(configured[0])) as reopened:
        assert reopened.get(f"/api/v1/runs/{run_id}/result").json() == original_result


def test_all_judgment_stages_require_successful_predecessor(client):
    no_previous = client.post("/api/v1/runs", json={"case_key": "D01", "stage": "collection"})
    assert no_previous.status_code == 409
    previous = None
    for stage in ("intake", "collection", "pre_submission"):
        run_id = enqueue(client, stage=stage, **({"previous_run_id": previous} if previous else {}))
        assert client.app.state.backend.work_once() == run_id
        assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "succeeded"
        previous = run_id


def test_result_is_not_overwritten_by_review_or_rerun(client):
    run_id = enqueue(client)
    client.app.state.backend.work_once()
    original = client.get(f"/api/v1/runs/{run_id}/result").json()
    response = client.patch(f"/api/v1/runs/{run_id}/review", json={"expected_revision": 0, "draft_text": "사람이 검토한 초안"})
    assert response.status_code == 200 and response.json()["revision"] == 1
    assert client.patch(f"/api/v1/runs/{run_id}/review", json={"expected_revision": 0, "draft_text": "충돌"}).status_code == 409
    assert client.get(f"/api/v1/runs/{run_id}/result").json() == original
    retry_id = enqueue(client)
    assert retry_id != run_id
    client.app.state.backend.work_once()
    assert client.get(f"/api/v1/runs/{retry_id}").json()["status"] == "succeeded"
    assert client.get(f"/api/v1/runs/{run_id}/result").json() == original


def test_source_view_is_scoped_and_immutable(client, configured):
    run_id = enqueue(client)
    docs = client.get(f"/api/v1/runs/{run_id}/documents").json()["documents"]
    original_url = f"/api/v1/runs/{run_id}/documents/{docs[0]['id']}"
    (configured[0].repository_root / configured[1][0]["path"]).write_bytes(b"tampered")
    response = client.get(original_url)
    assert response.content == DATA
    assert response.headers["x-content-type-options"] == "nosniff"
    other = client.post("/api/v1/documents", files={"file": ("other.md", b"other")}).json()
    assert client.get(f"/api/v1/runs/{run_id}/documents/{other['id']}").status_code == 404


def test_changed_source_after_enqueue_fails_worker(client, configured):
    run_id = enqueue(client)
    (configured[0].repository_root / configured[1][0]["path"]).write_bytes(b"tampered")
    client.app.state.backend.work_once()
    status = client.get(f"/api/v1/runs/{run_id}").json()
    assert status["status"] == "failed"
    assert status["error"]["code"] == "input_hash_mismatch"
    assert str(configured[0].repository_root) not in json.dumps(status)


def test_stage_failure_stops_later_steps_and_persists_error(client):
    calls = []
    def ok(result, _chunks):
        calls.append("ok")
        return result
    def fail(_result, _chunks):
        calls.append("fail")
        raise RuntimeError("private/path/or/key must not leak")
    run_id = enqueue(client)
    client.app.state.backend.work_once(stages=[Stage("first", ok), Stage("broken", fail), Stage("never", ok)])
    status = client.get(f"/api/v1/runs/{run_id}").json()
    assert calls == ["ok", "fail"]
    assert status["status"] == "failed"
    assert status["error"]["stage"] == "broken"
    assert [s["status"] for s in status["steps"]] == ["succeeded", "failed"]
    assert "private/path" not in json.dumps(status)


def test_two_workers_claim_a_run_only_once(client):
    run_id = enqueue(client)
    service = client.app.state.backend
    def work():
        return Backend(service.settings, service.sessions).work_once()
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(lambda _: work(), range(2)))
    assert sorted(str(x) for x in result) == sorted([run_id, "None"])
    assert service.get_run(run_id)["status"] == "succeeded"


def test_different_document_identities_with_identical_bytes(configured):
    fixture_dataset(configured[0].repository_root, duplicate_bytes=True)
    with TestClient(create_app(configured[0])) as client:
        run_id = enqueue(client)
        docs = client.get(f"/api/v1/runs/{run_id}/documents").json()["documents"]
        assert len(docs) == 2 and len({d["id"] for d in docs}) == 2
        assert len({d["sha256"] for d in docs}) == 1
        assert client.app.state.backend.work_once() == run_id
        assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "succeeded"


def test_invalid_ids_evaluation_case_and_unknown_fields_are_rejected(client):
    for body in ({"case_key": "E01"}, {"case_key": "../../D01"}, {"case_key": "D01", "path": "/etc/passwd"}):
        response = client.post("/api/v1/runs", json=body)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_request"
    assert client.get("/api/v1/runs/not-a-uuid").status_code == 422
    assert client.get(f"/api/v1/runs/{uuid4()}").status_code == 404


def test_upload_limits_dedup_and_unmatched_upload_rejection(client, configured):
    first = client.post("/api/v1/documents", files={"file": ("same.md", DATA)}).json()
    second = client.post("/api/v1/documents", files={"file": ("same.md", DATA)}).json()
    assert first["id"] == second["id"]
    assert client.post("/api/v1/documents", files={"file": ("empty.md", b"")}).status_code == 400
    large = b"x" * (configured[0].max_upload_bytes + 1)
    assert client.post("/api/v1/documents", files={"file": ("large.md", large)}).status_code == 413
    unmatched = client.post("/api/v1/documents", files={"file": ("unmatched.md", b"new request")}).json()
    response = client.post("/api/v1/runs", json={"case_key": "D01", "upload_ids": [unmatched["id"]]})
    assert response.status_code == 422 and response.json()["error"]["code"] == "upload_not_in_packet"


def test_optional_token_guards_operations(configured):
    base = configured[0]
    settings = Settings(base.repository_root, base.storage_root, base.database_url, api_token="test-only-token")
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/api/v1/cases").status_code == 401
        assert client.get("/api/v1/cases", headers={"Authorization": "Bearer test-only-token"}).status_code == 200


def test_recovery_marks_interrupted_run_failed(client):
    run_id = enqueue(client)
    service = client.app.state.backend
    with service.sessions.begin() as session:
        session.execute(update(Run).where(Run.id == run_id).values(status="running"))
    service.recover_run(run_id)
    assert service.get_run(run_id)["error"]["code"] == "worker_interrupted"
    assert service.work_once() is None


@pytest.mark.parametrize("field", ["input_snapshot", "config", "dataset_version"])
def test_modified_persisted_snapshot_or_config_fails(client, field):
    run_id = enqueue(client)
    service = client.app.state.backend
    with service.sessions.begin() as session:
        run = session.get(Run, run_id)
        if field == "dataset_version":
            run.dataset_version = "tampered"
        else:
            setattr(run, field, {**getattr(run, field), "unexpected": "tampered"})
    service.work_once()
    assert service.get_run(run_id)["error"]["code"] == "run_snapshot_changed"


def test_builder_cannot_return_another_packet(client, monkeypatch):
    import optidocu.backend.service as module
    original = module.build_chunk_set
    def wrong(*args, **kwargs):
        chunks, stats = original(*args, **kwargs)
        return chunks.model_copy(update={"request_id": "ANOTHER-REQUEST"}), stats
    monkeypatch.setattr(module, "build_chunk_set", wrong)
    run_id = enqueue(client)
    client.app.state.backend.work_once()
    assert client.app.state.backend.get_run(run_id)["error"]["code"] == "input_identity_mismatch"


def test_worker_cannot_overwrite_operator_recovery(client):
    entered, release = Event(), Event()
    def blocking(result, _chunks):
        entered.set()
        assert release.wait(10)
        return result
    run_id = enqueue(client)
    service = client.app.state.backend
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(service.work_once, [Stage("blocking", blocking)])
        try:
            assert entered.wait(10)
            service.recover_run(run_id)
        finally:
            release.set()
        assert future.result(timeout=10) == run_id
    status = service.get_run(run_id)
    assert status["status"] == "failed"
    assert status["error"]["code"] == "worker_interrupted"


def test_in_memory_app_reuses_migrated_connection(configured):
    base = configured[0]
    settings = Settings(base.repository_root, base.storage_root, "sqlite:///:memory:")
    with TestClient(create_app(settings)) as client:
        run_id = enqueue(client)
        assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "queued"


def test_sqlite_stage_record_and_recovery_are_serialized(client):
    service, engine = client.app.state.backend, client.app.state.engine
    run_id = enqueue(client)
    guarded, persist_stage, stage_entered, finish_stage = Event(), Event(), Event(), Event()

    def pause_before_stage_record(_connection, _cursor, statement, _parameters, _context, _many):
        # Pause after checking run status, but before reading/writing its stage.
        if "FROM stage_executions" in statement and not guarded.is_set():
            guarded.set()
            assert persist_stage.wait(10)

    def blocking(result, _chunks):
        stage_entered.set()
        assert finish_stage.wait(10)
        return result

    event.listen(engine, "before_cursor_execute", pause_before_stage_record)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            worker = pool.submit(service.work_once, [Stage("blocking", blocking)])
            try:
                assert guarded.wait(10)
                # Recovery needs a write transaction. It must already be blocked
                # while the event is between its state guard and stage insert.
                probe = sqlite3.connect(engine.url.database, timeout=0)
                try:
                    with pytest.raises(sqlite3.OperationalError, match="locked"):
                        probe.execute("BEGIN IMMEDIATE")
                finally:
                    probe.close()
                recovery = pool.submit(service.recover_run, run_id)
                persist_stage.set()
                assert stage_entered.wait(10)
                recovery.result(timeout=10)
            finally:
                persist_stage.set()
                finish_stage.set()
            assert worker.result(timeout=10) == run_id
    finally:
        event.remove(engine, "before_cursor_execute", pause_before_stage_record)
    status = service.get_run(run_id)
    assert status["status"] == "failed"
    assert status["error"]["code"] == "worker_interrupted"
    assert [step["status"] for step in status["steps"]] == ["failed"]
