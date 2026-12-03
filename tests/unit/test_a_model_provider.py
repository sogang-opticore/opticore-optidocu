import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pydantic import BaseModel

from optidocu.a_pipeline.provider import ModelClient, ModelError
from optidocu.llm.client import LLMConfig, inline_schema, load_config


class Output(BaseModel):
    value: str


class Nested(BaseModel):
    items: list[Output]


def test_deepseek_json_retry_and_private_trace(monkeypatch):
    monkeypatch.setenv("OPTIDOCU_LLM_PROVIDER", "deepseek")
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
    # DeepSeek 를 고르고 키가 없으면 다른 공급자의 키(예: OPENROUTER_API_KEY)를 빌리지 않고 실패한다.
    monkeypatch.setenv("OPTIDOCU_LLM_PROVIDER", "deepseek")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("OPTIDOCU_LLM_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "unused")
    client = ModelClient()
    with pytest.raises(ModelError, match="인증"):
        client.complete("A2", "extract", {}, Output)
    assert client.trace[0]["status"] == "error"


def test_provider_selection_from_environment():
    assert load_config({}).provider == "local"                       # 키가 없으면 자가 모델
    assert load_config({}).model == "qwen2.5:3b"
    assert load_config({"DEEPSEEK_API_KEY": "k"}).provider == "deepseek"   # 옛 설정은 그대로
    assert load_config({"DEEPSEEK_API_KEY": "k", "OPTIDOCU_CHAT_MODEL": "deepseek-x"}).model == "deepseek-x"
    openai = load_config({"OPTIDOCU_LLM_PROVIDER": "openai", "OPTIDOCU_LLM_API_KEY": "secret-value",
                          "OPTIDOCU_LLM_MODEL": "m1", "OPTIDOCU_LLM_BASE_URL": "https://llm.example/v1/"})
    assert (openai.base_url, openai.model, openai.json_mode) == ("https://llm.example/v1", "m1", "schema")
    assert "secret-value" not in repr(openai) and "secret-value" not in json.dumps(openai.describe())
    assert load_config({"OPTIDOCU_LLM_PROVIDER": "anthropic"}).json_mode == "tool"
    # compose 의 자가 모델 주소 · 모델은 자가 모델일 때만 — DeepSeek 키를 넣으면 DeepSeek 주소로 간다
    compose = {"OPTIDOCU_LOCAL_LLM_URL": "http://llm:11434/v1", "OPTIDOCU_LOCAL_MODEL": "exaone3.5:2.4b"}
    assert (load_config(compose).base_url, load_config(compose).model) == ("http://llm:11434/v1", "exaone3.5:2.4b")
    assert load_config({**compose, "DEEPSEEK_API_KEY": "k"}).base_url == "https://api.deepseek.com"
    assert load_config({**compose, "DEEPSEEK_API_KEY": "k"}).model == "deepseek-flash"
    with pytest.raises(ModelError):
        load_config({"OPTIDOCU_LLM_PROVIDER": "unknown"})
    with pytest.raises(ModelError):
        load_config({"OPTIDOCU_LLM_PROVIDER": "openai", "OPTIDOCU_LLM_BASE_URL": "file:///etc/passwd"})


def test_openai_provider_requires_model_name():
    client = ModelClient(LLMConfig("openai", "https://llm.example/v1", "", "k"))
    with pytest.raises(ModelError, match="OPTIDOCU_LLM_MODEL"):
        client.complete("B", "x", {}, Output)


def test_inline_schema_removes_references():
    schema = inline_schema(Nested.model_json_schema())
    assert "$defs" not in json.dumps(schema) and "$ref" not in json.dumps(schema)
    assert schema["properties"]["items"]["items"]["properties"]["value"]["type"] == "string"


class _Fake:
    """한 번에 한 요청을 받아 기록하고, 정해 둔 응답을 돌려주는 가짜 공급자 서버."""

    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
                status, reply = fake.replies.pop(0)
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def fake():
    servers = []

    def make(replies):
        servers.append(_Fake(replies))
        return servers[-1]

    yield make
    for server in servers:
        server.close()


def _chat(content, finish="stop"):
    return {"id": "r1", "model": "served", "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
            "choices": [{"finish_reason": finish, "message": {"role": "assistant", "content": content}}]}


def test_local_openai_compatible_server_without_key(fake):
    server = fake([(200, _chat('```json\n{"value": "로컬"}\n```'))])
    client = ModelClient(LLMConfig("local", server.url + "/v1", "small-model"))
    assert client.complete("B.answer", "답", {"q": "질문"}, Output).value == "로컬"
    request = server.requests[0]
    assert request["path"] == "/v1/chat/completions" and "authorization" not in request["headers"]
    body = request["body"]
    assert body["model"] == "small-model" and body["temperature"] == 0 and body["seed"] == 7
    assert body["response_format"]["type"] == "json_schema"
    assert "$defs" not in json.dumps(body["response_format"])
    assert client.trace[0]["usage"]["total_tokens"] == 5 and client.trace[0]["provider"] == "local"


def test_external_openai_compatible_key_header_and_retry(fake):
    server = fake([(200, _chat("not json")), (200, _chat('{"value": "외부"}'))])
    client = ModelClient(LLMConfig("openai", server.url + "/v1", "ext-model", "dummy-key"))
    assert client.complete("A2", "x", {}, Output).value == "외부"
    assert server.requests[0]["headers"]["authorization"] == "Bearer dummy-key"
    assert server.requests[1]["body"]["messages"][-1]["content"].startswith("Generate the full JSON")
    assert "dummy-key" not in json.dumps(client.trace)


def test_reasoning_model_gets_completion_token_field_and_default_temperature(fake):
    # 추론 모델은 max_tokens · temperature 0 을 거절한다(HTTP 400) — 환경 변수로 필드 이름을 바꾸고 온도는 보내지 않는다
    config = load_config({"OPTIDOCU_LLM_PROVIDER": "openai", "OPTIDOCU_LLM_MODEL": "reasoner", "OPTIDOCU_LLM_API_KEY": "k",
                          "OPTIDOCU_LLM_TOKEN_FIELD": "max_completion_tokens", "OPTIDOCU_LLM_TEMPERATURE": "default",
                          "OPTIDOCU_LLM_MAX_TOKENS": "16000"})
    assert (config.token_field, config.temperature, config.max_tokens) == ("max_completion_tokens", None, 16000)
    server = fake([(200, _chat('{"value": "추론"}'))])
    client = ModelClient(LLMConfig("openai", server.url + "/v1", "reasoner", "k", token_field=config.token_field,
                                   temperature=config.temperature, max_tokens=config.max_tokens))
    assert client.complete("A2", "x", {}, Output).value == "추론"
    body = server.requests[0]["body"]
    assert body["max_completion_tokens"] == 16000 and "max_tokens" not in body and "temperature" not in body
    # 기본은 지금까지와 같다
    plain = load_config({"OPTIDOCU_LLM_PROVIDER": "openai", "OPTIDOCU_LLM_MODEL": "m", "OPTIDOCU_LLM_API_KEY": "k"})
    assert (plain.token_field, plain.temperature) == ("max_tokens", 0.0)
    with pytest.raises(ModelError):
        load_config({"OPTIDOCU_LLM_PROVIDER": "openai", "OPTIDOCU_LLM_TEMPERATURE": "warm"})
    with pytest.raises(ModelError):
        load_config({"OPTIDOCU_LLM_PROVIDER": "anthropic", "OPTIDOCU_LLM_TOKEN_FIELD": "max_completion_tokens"})


def test_external_http_error_hides_key(fake):
    server = fake([(401, {"error": {"message": "bad key"}})])
    client = ModelClient(LLMConfig("openai", server.url + "/v1", "ext-model", "dummy-key"))
    with pytest.raises(ModelError) as caught:
        client.complete("A2", "x", {}, Output)
    assert "401" in str(caught.value) and "dummy-key" not in str(caught.value)
    assert client.trace[0]["http_status"] == 401


def test_incomplete_generation_is_rejected(fake):
    server = fake([(200, _chat('{"value": "잘', "length")), (200, _chat('{"value": "잘', "length"))])
    client = ModelClient(LLMConfig("local", server.url + "/v1", "small-model"))
    with pytest.raises(ModelError, match="스키마"):
        client.complete("A2", "x", {}, Output)


def test_anthropic_tool_call(fake):
    reply = {"id": "msg_1", "model": "served", "stop_reason": "tool_use",
             "usage": {"input_tokens": 10, "output_tokens": 4},
             "content": [{"type": "tool_use", "id": "t1", "name": "respond", "input": {"value": "도구"}}]}
    server = fake([(200, reply)])
    client = ModelClient(LLMConfig("anthropic", server.url, "claude-test", "dummy-key", json_mode="tool"))
    assert client.complete("B.answer", "x", {"q": 1}, Output).value == "도구"
    request = server.requests[0]
    assert request["path"] == "/v1/messages"
    assert request["headers"]["x-api-key"] == "dummy-key" and request["headers"]["anthropic-version"]
    body = request["body"]
    assert body["tool_choice"] == {"type": "tool", "name": "respond"} and body["system"].startswith("Return")
    assert client.trace[0]["usage"] == {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}


def test_unreachable_local_server_is_a_model_error():
    client = ModelClient(LLMConfig("local", "http://127.0.0.1:9/v1", "m", timeout=2))
    with pytest.raises(ModelError, match="자가 모델"):
        client.complete("B", "x", {}, Output)
