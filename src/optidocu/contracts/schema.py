"""JSON Schema 내보내기 — 모델에서 지어 `contracts/schema/<종류>.schema.json` 에 쓴다. 이 파일들은 손으로 고치지 않는다.

    python -m optidocu.contracts schema           # 다시 쓴다
    python -m optidocu.contracts schema --check   # 쓰지 않고, 지금 파일이 모델과 바이트까지 같은지만 본다

같은 모델이면 같은 바이트가 나온다(칸 차례 = 모델 정의 차례 · 들여쓰기 2 · 끝에 줄바꿈 하나).
다른 언어 · 도구(웹 화면 · API 문서)가 공통 구조를 읽을 때 이 파일을 쓴다. 정본은 언제나 파이썬 모델이다.
"""

from __future__ import annotations

import json
from pathlib import Path

from optidocu.contracts.common import CONTRACT_VERSION
from optidocu.contracts.validate import MODELS

SCHEMA_DIR = Path(__file__).resolve().parent / "schema"


def schema_of(kind: str) -> dict:
    body = MODELS[kind].model_json_schema()
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"urn:optidocu:contracts:{CONTRACT_VERSION}:{kind}",
        "$comment": "생성 파일 — 손으로 고치지 않는다. python -m optidocu.contracts schema 로 다시 짓는다.",
        **body,
    }


def render(kind: str) -> bytes:
    return (json.dumps(schema_of(kind), ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def file_name(kind: str) -> str:
    return f"{kind}.schema.json"


def write_all(out: Path = SCHEMA_DIR) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for kind in MODELS:
        path = out / file_name(kind)
        path.write_bytes(render(kind))
        written.append(path)
    return written


def differing(out: Path = SCHEMA_DIR) -> list[str]:
    """모델과 다른(또는 없는) 스키마 파일 이름."""
    return [file_name(k) for k in MODELS
            if not (out / file_name(k)).is_file() or (out / file_name(k)).read_bytes() != render(k)]
