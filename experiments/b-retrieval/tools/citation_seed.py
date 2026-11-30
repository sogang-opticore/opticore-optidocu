"""이미 받은 응답 다시 쓰기 — 호출 내용(지시문 · 형식 · 머리말 · 입력)이 앞선 실험과 글자까지 같으면 그 응답을 새 key 로 옮긴다.

    python experiments/b-retrieval/tools/citation_seed.py artifacts/b-retrieval/exp6/6-6/calls-v2bc.jsonl \\
        --out artifacts/b-retrieval/exp6/6-6/responses-v2bc.jsonl --from artifacts/b-retrieval/exp6/6-4

- 답변 호출(calls-*.jsonl ↔ responses-*.jsonl)과 채점 호출(judge-calls-*.jsonl ↔ judge-*.jsonl) 모두 같은 규칙.
- 모델은 temperature 0 이어도 같은 입력에 늘 같은 답을 내지 않는다. 바꾼 곳이 없는 문항은 앞선 응답을 그대로 써서
  견줄 때 바꾼 곳의 효과만 남긴다(기록 #33).
- --out 이 이미 있으면 그 key 는 건너뛴다. 옮긴 줄을 덧붙이고, 남은 호출은 citation_llm.py 가 채운다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path


def read_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] \
        if path.exists() else []


def fingerprint(call: dict) -> str:
    body = {k: call.get(k) for k in ("instruction", "schema", "preamble", "payload")}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("calls", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--from", dest="sources", type=Path, nargs="+", required=True, help="앞선 실험 폴더들")
    args = parser.parse_args(argv)
    known: dict[str, dict] = {}
    for folder in args.sources:
        for calls_path in sorted(folder.glob("*calls-*.jsonl")):
            if calls_path.name.startswith("calls-"):
                answer_path = folder / calls_path.name.replace("calls-", "responses-", 1)
            elif calls_path.name.startswith("judge-calls-"):
                answer_path = folder / calls_path.name.replace("judge-calls-", "judge-", 1)
            else:
                continue
            responses = {r["key"]: r for r in read_lines(answer_path) if r.get("ok")}
            for call in read_lines(calls_path):
                if call["key"] in responses:
                    known.setdefault(fingerprint(call), responses[call["key"]])
    done = {r["key"] for r in read_lines(args.out)}
    rows = []
    for call in read_lines(args.calls):
        hit = known.get(fingerprint(call))
        if call["key"] not in done and hit:
            rows.append({**hit, "key": call["key"], "reused_from": hit["key"]})
    with args.out.open("a", encoding="utf-8") as handle:
        handle.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    total = len(read_lines(args.calls))
    print(json.dumps({"calls": total, "reused": len(rows), "already": len(done), "known": len(known)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
