"""The frontend sees explicit success, error, result and auth contracts."""

from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from optidocu.backend.app import create_app
from optidocu.backend.config import Settings
from optidocu.backend.schemas import RunDetailResponse, RunResponse


def application(tmp_path, token=None):
    return create_app(Settings(Path.cwd(), tmp_path, "sqlite:///:memory:", api_token=token))


def response_ref(schema, path, method, status):
    return schema["paths"][path][method]["responses"][str(status)]["content"]["application/json"]["schema"]["$ref"]


def test_success_models_and_custom_error_envelope_are_documented(tmp_path):
    schema = application(tmp_path).openapi()
    expected = [
        ("/health", "get", 200, "HealthResponse"),
        ("/api/v1/cases", "get", 200, "CasesResponse"),
        ("/api/v1/documents", "post", 201, "DocumentResponse"),
        ("/api/v1/rfqs", "post", 201, "RfqIntakeResponse"),
        ("/api/v1/rfqs", "get", 200, "RfqIntakesResponse"),
        ("/api/v1/rfqs/{intake_id}", "get", 200, "RfqIntakeResponse"),
        ("/api/v1/rfqs/{intake_id}", "patch", 200, "RfqIntakeResponse"),
        ("/api/v1/rfqs/{intake_id}/chunks", "get", 200, "IntakeChunksResponse"),
        ("/api/v1/runs", "post", 202, "RunResponse"),
        ("/api/v1/runs/{run_id}", "get", 200, "RunDetailResponse"),
        ("/api/v1/runs/{run_id}/result", "get", 200, "ResultResponse"),
        ("/api/v1/runs/{run_id}/documents", "get", 200, "RunDocumentsResponse"),
        ("/api/v1/runs/{run_id}/review", "get", 200, "ReviewResponse"),
        ("/api/v1/runs/{run_id}/review", "patch", 200, "ReviewResponse"),
        ("/api/v1/a-pipeline/me", "get", 200, "Me"),
        ("/api/v1/a-pipeline/workflows", "get", 200, "Workflows"),
        ("/api/v1/history/records", "get", 200, "HistoryRecords"),
        ("/api/v1/history/cases/{case_id}", "get", 200, "HistoryCaseDetail"),
        ("/api/v1/history/document", "get", 200, "HistoryDocument"),
    ]
    for path, method, status, model in expected:
        assert response_ref(schema, path, method, status) == f"#/components/schemas/{model}"
    errors = set()
    for operations in schema["paths"].values():
        for operation in operations.values():
            for status, response in operation["responses"].items():
                if int(status) >= 400:
                    errors.add(int(status))
                    assert response["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/ErrorEnvelope"
    assert errors == {400, 401, 403, 404, 409, 413, 415, 422, 500, 502, 503}
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    result = schema["components"]["schemas"]["ResultResponse"]["properties"]["result"]
    assert result["$ref"].endswith("/PacketResult")
    assert schema["components"]["schemas"]["DocumentResponse"]["properties"]["created_at"]["format"] == "date-time"
    assert "steps" not in schema["components"]["schemas"]["RunResponse"]["properties"]
    assert "steps" in schema["components"]["schemas"]["RunDetailResponse"]["properties"]
    for path in ("/api/v1/runs/{run_id}/documents/{document_id}", "/api/v1/rfqs/{intake_id}/documents/{document_id}"):
        download = schema["paths"][path]["get"]["responses"]["200"]
        assert set(download["content"]) == {"application/octet-stream"}
    intake_form = schema["paths"]["/api/v1/rfqs"]["post"]["requestBody"]["content"]
    assert set(intake_form) == {"multipart/form-data"}


def test_run_dto_preserves_timestamps_and_both_step_error_shapes():
    value = {"id": str(uuid4()), "case_key": "D01", "stage": "intake", "status": "queued", "mode": "stub",
             "dataset_version": "test", "packet_sha256": "a" * 64, "input_sha256": "b" * 64,
             "config_sha256": "c" * 64, "previous_run_id": None, "created_at": "2026-11-17T01:02:03+00:00",
             "started_at": None, "finished_at": None, "error": None, "notice": "stub"}
    assert RunResponse.model_validate(value).model_dump(mode="json") == value
    for error in ({"code": "stage_failed", "message": "failed"},
                  {"code": "worker_interrupted", "message": "failed", "stage": "worker"}):
        detail = {**value, "steps": [{"name": "extraction", "ordinal": 1, "status": "failed",
                    "input_sha256": None, "output_sha256": None, "started_at": None, "finished_at": None,
                    "error": error}]}
        assert RunDetailResponse.model_validate(detail).model_dump(mode="json") == detail


def test_bearer_security_matches_optional_token_configuration(tmp_path):
    public_app = application(tmp_path / "public")
    assert "security" not in public_app.openapi()["paths"]["/api/v1/runs"]["post"]
    protected_app = application(tmp_path / "protected", "test-token")
    schema = protected_app.openapi()
    assert schema["components"]["securitySchemes"]["ApiBearerToken"] == {"type": "http", "scheme": "bearer"}
    assert schema["paths"]["/api/v1/runs"]["post"]["security"] == [{"ApiBearerToken": []}]
    assert "security" not in schema["paths"]["/health"]["get"]
    run_path = f"/api/v1/runs/{uuid4()}"
    with TestClient(public_app) as client:
        assert client.get(run_path).status_code == 404
    with TestClient(protected_app) as client:
        denied = client.get(run_path)
        assert denied.status_code == 401
        assert denied.json()["error"]["code"] == "unauthorized"
        assert client.get(run_path, headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get(run_path, headers={"Authorization": "Bearer test-token"}).status_code == 404
        invalid = client.post("/api/v1/runs", json={"case_key": "E01"}, headers={"Authorization": "Bearer test-token"})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "invalid_request"
