import pytest
from pydantic import BaseModel

from optidocu.a_pipeline.provider import ModelClient, ModelError


class Output(BaseModel):
    value: str


def test_deepseek_json_retry_and_private_trace(monkeypatch):
    client = ModelClient()
    answers = iter(["{}", '{"value":"ok"}'])

    def post(body, audit):
        assert body["model"] == "deepseek-flash"
        assert body["response_format"] == {"type": "json_object"}
        assert "value" in body["messages"][0]["content"]
        return {"choices": [{"finish_reason": "stop", "message": {"content": next(answers)}}]}

    monkeypatch.setattr(client, "_post", post)
    assert client.complete("A2", "extract", {"source": "private-rfq"}, Output).value == "ok"
    assert [entry["status"] for entry in client.trace] == ["error", "ok"]
    assert "private-rfq" not in str(client.trace)


def test_missing_key_does_not_use_other_provider(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "unused")
    client = ModelClient()
    with pytest.raises(ModelError, match="인증"):
        client.complete("A2", "extract", {}, Output)
    assert client.trace[0]["status"] == "error"
