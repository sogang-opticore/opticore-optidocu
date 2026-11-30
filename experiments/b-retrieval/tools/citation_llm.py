"""LLM 호출 실행기 — 준비한 호출 목록(JSONL)을 제품 LLM 클라이언트로 차례로 보내고 응답을 저장한다(실험 6, 서버에서 실행).

    set -a; . ~/.config/optidocu/model.env; set +a          # 키는 환경 변수로만 — 값을 출력하지 않는다
    PYTHONPATH=src:experiments/b-retrieval/tools python experiments/b-retrieval/tools/citation_llm.py calls.jsonl \\
        --out responses.jsonl

호출 한 줄: {"key", "stage", "instruction": "모듈:이름", "schema": "모듈:이름", "preamble": "모듈:이름"(선택), "payload": {...}}
응답 한 줄: {"key", "ok", "result"(모델이 낸 JSON), "error", "usage", "duration_ms", "attempts", "model"}
- 이미 응답이 있는 key 는 건너뛴다 — 다시 돌려도 호출이 반복되지 않는다.
- 제품 클라이언트 설정(OPTIDOCU_LLM_PROVIDER · DEEPSEEK_API_KEY …)을 그대로 쓴다. temperature 0 은 클라이언트 기본값이다.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
from pathlib import Path


def resolve(ref: str):
    module, _, name = ref.partition(":")
    return getattr(importlib.import_module(module), name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("calls", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=0, help="이번에 보낼 최대 호출 수(0 = 전부)")
    parser.add_argument("--pause", type=float, default=0.0, help="호출 사이 쉬는 초")
    parser.add_argument("--check", action="store_true", help="설정만 확인하고 호출하지 않는다(키 값은 보이지 않음)")
    args = parser.parse_args(argv)

    from optidocu.llm.client import ModelClient, ModelError

    client = ModelClient()
    described = client.config.describe()
    print(json.dumps({k: described.get(k) for k in ("provider", "model", "key_configured", "external")}, ensure_ascii=False))
    if args.check:
        return 0
    done = set()
    if args.out.exists():
        done = {json.loads(line)["key"] for line in args.out.read_text(encoding="utf-8").splitlines() if line.strip()}
    calls = [json.loads(line) for line in args.calls.read_text(encoding="utf-8").splitlines() if line.strip()]
    todo = [c for c in calls if c["key"] not in done]
    if args.limit:
        todo = todo[:args.limit]
    print(f"호출 {len(calls)} · 이미 응답 {len(done)} · 이번에 보냄 {len(todo)}", flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("a", encoding="utf-8") as handle:
        for number, call in enumerate(todo, 1):
            client.trace.clear()
            instruction = resolve(call["instruction"]) if ":" in call["instruction"] else call["instruction"]
            schema = resolve(call["schema"])
            preamble = resolve(call["preamble"]) if call.get("preamble") else None
            row = {"key": call["key"], "ok": False, "result": None, "error": None}
            try:
                kwargs = {"preamble": preamble} if preamble else {}
                result = client.complete(call["stage"], instruction, call["payload"], schema, **kwargs)
                row.update(ok=True, result=result.model_dump())
            except ModelError as exc:
                row["error"] = str(exc)
            usage = {}
            for audit in client.trace:
                for k, v in (audit.get("usage") or {}).items():
                    usage[k] = usage.get(k, 0) + v
            row.update(usage=usage, duration_ms=sum(a.get("duration_ms", 0) for a in client.trace),
                       attempts=len(client.trace), model=client.chat_model)
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            if number % 10 == 0 or number == len(todo):
                print(f"{number}/{len(todo)}", flush=True)
            if args.pause:
                time.sleep(args.pause)
    return 0


if __name__ == "__main__":
    sys.exit(main())
