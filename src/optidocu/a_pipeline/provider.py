"""A 파이프라인의 모델 호출 — 공통 어댑터(`optidocu.llm`)를 그대로 쓴다. 검색 · 임베딩은 앱 서버에서 돈다.

예전에는 이 파일이 DeepSeek 만 불렀다. 지금은 `OPTIDOCU_LLM_PROVIDER` 로 자가 모델 · OpenAI 호환 · Anthropic ·
DeepSeek 를 고르고, `DEEPSEEK_API_KEY` 만 둔 옛 설정은 그대로 DeepSeek 로 간다(`optidocu/llm/__init__.py` 의 표).
"""
from optidocu.llm.client import LLMConfig, ModelClient, ModelError, load_config

__all__ = ["LLMConfig", "ModelClient", "ModelError", "load_config"]
