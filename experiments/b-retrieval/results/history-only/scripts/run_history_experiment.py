#!/usr/bin/env python3
"""Run and score the Experiment 1 history case-focus pilot on dev."""

from __future__ import annotations

import argparse
import json
import os
import runpy
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


TOOLS = Path("experiments/b-retrieval/tools")
DATA = Path("datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev")
CONFIG = Path("configs/b-pipeline/retrieval.json")
MODES = ("history", "mixed")
FLAGS = ("false", "true")
TOTAL_QUESTIONS = 150

COMMON_PARAMS = {
    "chunk_size": 400,
    "chunk_overlap": 80,
    "rrf_k": 60,
    "dense_weight": 1.0,
    "sparse_weight": 1.0,
    "code_weight": 1.0,
    "per_document": 0,
    "table_atomic": False,
}


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def prepare_environment(repo: Path, explicit_model_dir: Path | None) -> dict[str, str]:
    model_dir = explicit_model_dir
    if model_dir is None:
        configured = os.environ.get("OPTIDOCU_E5_DIR")
        model_dir = Path(configured) if configured else Path("artifacts/models/multilingual-e5-small")
    model_dir = (repo / model_dir.expanduser()).resolve()

    for filename in ("model_quantized.onnx", "tokenizer.json"):
        if not (model_dir / filename).is_file():
            raise ValueError(f"E5 파일이 없습니다: {model_dir / filename}. --e5-dir로 경로를 지정하세요.")

    env = {name: value for name, value in os.environ.items() if not name.startswith("OPTIDOCU_QA_")}
    env["OPTIDOCU_E5_DIR"] = str(model_dir)
    env["OPTIDOCU_QA_RETRIEVAL_CONFIG"] = str(repo / CONFIG)
    return env


def run_searches(repo: Path, output_dir: Path, env: dict[str, str]) -> None:
    preflight = (
        "import sys; sys.path.insert(0, 'src'); "
        "from optidocu.a_pipeline.retrieval import local_embedder; "
        "model = local_embedder(); "
        "print('E5 OK:', len(model.encode(['포장 요구'], query=True)[0])); "
        "print('embedding:', model.signature)"
    )
    subprocess.run([sys.executable, "-c", preflight], cwd=repo, env=env, check=True)

    for flag in FLAGS:
        params = {
            "history": {**COMMON_PARAMS, "case_focus": flag == "true"},
            "rfq": {**COMMON_PARAMS, "header_chunks": 50},
        }
        print(f"\n=== case_focus={flag} ===", flush=True)
        subprocess.run(
            [
                sys.executable,
                str(TOOLS / "product_hits.py"),
                "--split", "dev",
                "--budget", "plan",
                "--no-rfq-codes",
                "--params", json.dumps(params),
                "--work", str(output_dir / "cache"),
                "--output", str(output_dir / f"focus-{flag}.jsonl"),
            ],
            cwd=repo,
            env=env,
            check=True,
        )


def check_run_metadata(output_dir: Path) -> None:
    metadata = [read_json(output_dir / f"focus-{flag}.meta.json") for flag in FLAGS]
    comparable = []
    for flag, meta in zip(FLAGS, metadata, strict=True):
        if (
            meta["split"] != "dev"
            or meta["questions"] != TOTAL_QUESTIONS
            or meta["budget"] != "plan"
            or meta["rfq_codes_in_mixed"] is not False
        ):
            raise ValueError(f"focus-{flag}.meta.json의 분할·예산·RFQ 번호 보강 설정을 확인하세요.")

        settings = dict(meta["settings"])
        history = dict(settings["history"])
        if history.pop("case_focus") is not (flag == "true"):
            raise ValueError(f"focus-{flag}.meta.json의 case_focus 값이 파일명과 다릅니다.")
        settings["history"] = history
        comparable.append((meta["commit"], meta["embedding"], meta["table_header"], settings))

    if comparable[0] != comparable[1]:
        raise ValueError("두 실행의 커밋·임베딩·검색 설정이 case_focus 외에도 다릅니다.")


def score_searches(repo: Path, output_dir: Path) -> dict:
    check_run_metadata(output_dir)
    gold = read_jsonl(repo / DATA / "gold.jsonl")
    counts = Counter(question["mode"] for question in gold)
    expected_ids = {question["id"] for question in gold}
    if counts != {"history": 50, "mixed": 50, "current": 50} or len(expected_ids) != TOTAL_QUESTIONS:
        raise ValueError("B450 v1.2 개발셋의 고유 문항 150개와 유형별 50개를 확인하세요.")

    evaluate = runpy.run_path(str(repo / TOOLS / "score.py"))["evaluate"]
    passed = {}
    for flag in FLAGS:
        predictions = read_jsonl(output_dir / f"focus-{flag}.jsonl")
        by_id = {row["id"]: row["hits"] for row in predictions}
        if len(predictions) != TOTAL_QUESTIONS or set(by_id) != expected_ids:
            raise ValueError(f"focus-{flag}.jsonl의 개발 문항 150개가 누락되었거나 중복되었습니다.")

        passed[flag] = {mode: set() for mode in MODES}
        for question in gold:
            mode = question["mode"]
            if mode not in MODES:
                continue
            hits = [hit for hit in by_id[question["id"]] if hit["source"] == "history"]
            result = evaluate(question, hits, match="reviewed")
            facts = [fact for fact in result["facts"] if "history" in fact["sources"]]
            if facts and all(fact["found"] for fact in facts):
                passed[flag][mode].add(question["id"])

    report = {}
    for mode in MODES:
        off, on = passed["false"][mode], passed["true"][mode]
        report[mode] = {
            "n": counts[mode],
            "off": len(off),
            "on": len(on),
            "delta": len(on) - len(off),
            "recovered_ids": sorted(on - off),
            "lost_ids": sorted(off - on),
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="저장소 루트. 기본값은 현재 폴더.")
    parser.add_argument("--e5-dir", type=Path, help="두 모델 파일이 있는 경로. 상대 경로는 저장소 기준.")
    parser.add_argument("--out", type=Path, help="결과 폴더. 상대 경로는 저장소 기준.")
    parser.add_argument("--score-only", action="store_true", help="--out의 기존 2회 검색 결과만 다시 채점.")
    args = parser.parse_args()
    if args.score_only and args.out is None:
        parser.error("--score-only에는 기존 --out 경로가 필요합니다.")

    repo = args.repo.expanduser().resolve()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    output_dir = (repo / (args.out or Path("artifacts/b-retrieval") / f"exp1-dev-{stamp}").expanduser()).resolve()

    try:
        for relative in (TOOLS / "product_hits.py", TOOLS / "score.py", DATA / "gold.jsonl", CONFIG):
            if not (repo / relative).is_file():
                raise ValueError(f"저장소 파일을 찾지 못했습니다: {repo / relative}. 저장소 루트에서 실행하세요.")
        if not args.score_only:
            env = prepare_environment(repo, args.e5_dir)
            if output_dir.exists() and any(output_dir.iterdir()):
                raise ValueError(f"기존 결과가 있습니다: {output_dir}. 새 --out 경로를 쓰세요.")
            output_dir.mkdir(parents=True, exist_ok=True)
            print(f"결과 폴더: {output_dir}", flush=True)
            run_searches(repo, output_dir, env)

        report = score_searches(repo, output_dir)
        summary = json.dumps(report, ensure_ascii=False, indent=2)
        summary_path = output_dir / "history-summary.json"
        summary_path.write_text(summary + "\n", encoding="utf-8")
        print(summary)
        print(f"\n저장 위치: {summary_path}")
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"준비 또는 검색 명령이 종료 코드 {exc.returncode}로 실패했습니다. 위 로그를 확인하세요.") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()

