"""LLM 호출 공통 모듈 — 자가 모델(서버에서 도는 공개 모델)과 외부 API 를 같은 인터페이스로 부른다.

A 파이프라인(A2~A5)과 B 파이프라인(질의응답)이 모두 `ModelClient.complete(stage, instruction, payload, schema)` 하나로
모델을 부른다. 어느 모델로 갈지는 환경 변수로만 정한다(키는 저장소에 두지 않는다 — `.env.example` 은 이름만).

| 공급자(`OPTIDOCU_LLM_PROVIDER`) | 통신 | 기본 주소 | 키 |
|---|---|---|---|
| `local`(키가 없을 때 기본) | OpenAI 호환 `/chat/completions` | `http://127.0.0.1:11434/v1`(Ollama) | 없음 |
| `openai`(OpenAI 호환 외부 API 전부 — OpenAI · vLLM · OpenRouter 등) | 같음 | `https://api.openai.com/v1` | `OPTIDOCU_LLM_API_KEY` |
| `anthropic` | Messages API(도구 호출로 JSON 고정) | `https://api.anthropic.com` | `OPTIDOCU_LLM_API_KEY` |
| `deepseek`(옛 설정 — `DEEPSEEK_API_KEY` 만 있으면 자동) | OpenAI 호환 | `https://api.deepseek.com` | `DEEPSEEK_API_KEY` |
"""
from optidocu.llm.client import LLMConfig, ModelClient, ModelError, load_config

__all__ = ["LLMConfig", "ModelClient", "ModelError", "load_config"]
