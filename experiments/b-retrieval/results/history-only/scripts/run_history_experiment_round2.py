#!/usr/bin/env python3
"""Task 5 / job 1 round 2: history-search tuning and frozen validation."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import runpy
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean


TOOLS = Path("experiments/b-retrieval/tools")
DATA = Path("datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
CONFIG = Path("configs/b-pipeline/retrieval.json")
KST = timezone(timedelta(hours=9), "KST")
CHAR_CAP = 2400
HISTORY_DEPTH = 16
K_VALUES = {"history": (1, 3, 6, 12, 16), "mixed": (2, 3, 4, 6, 12, 16)}
FIXED_K = {"history": 6, "mixed": 3}
HISTORY_CASE = re.compile(r"(?<![A-Za-z0-9])H\d{2}(?![A-Za-z0-9])", re.I)
REQUEST_NUMBER = re.compile(r"\bREQ-[A-Z0-9]+-\d{4}-\d+\b", re.I)

COMMON = {"per_document": 0, "table_atomic": False, "case_focus": True}
RFQ = {
    "top_k": 6, "chunk_size": 400, "chunk_overlap": 80, "rrf_k": 60,
    "dense_weight": 1.0, "sparse_weight": 1.0, "code_weight": 1.0,
    "header_chunks": 50, "per_document": 0, "table_atomic": False,
}
BOTH = {"history_top_k": HISTORY_DEPTH, "rfq_top_k": 3}


def history_parameters(size, overlap, rrf, weights):
    dense, sparse, code = weights
    return {
        **COMMON, "top_k": HISTORY_DEPTH, "chunk_size": size, "chunk_overlap": overlap,
        "rrf_k": rrf, "dense_weight": dense, "sparse_weight": sparse, "code_weight": code,
    }


BASELINE = "c400-o80-r60"
GRID = {
    f"c{size}-o{overlap}-r{rrf}": history_parameters(size, overlap, rrf, (1, 1, 1))
    for size, overlap in ((400, 80), (400, 0), (200, 40), (300, 60), (800, 160))
    for rrf in (60, 20, 100)
}
GRID["c400-o80-r60-dense2"] = history_parameters(400, 80, 60, (2, 1, 1))
GRID["c400-o80-r60-code0"] = history_parameters(400, 80, 60, (1, 1, 0))


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path: Path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest_files(repo: Path, paths) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(repo).as_posix().encode())
        digest.update(b"\x00")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def engine_signature(repo: Path) -> str:
    paths = list((repo / "src/optidocu").rglob("*.py"))
    paths += [repo / CONFIG, repo / TOOLS / "product_hits.py", repo / TOOLS / "score.py",
              repo / "requirements-a-search.txt", repo / "pyproject.toml"]
    digest = hashlib.sha256(Path(__file__).read_bytes())
    digest.update(bytes.fromhex(digest_files(repo, paths)))
    return digest.hexdigest()


def model_environment(repo: Path, option: Path | None) -> dict[str, str]:
    directory = option or Path(os.environ.get("OPTIDOCU_E5_DIR") or "artifacts/models/multilingual-e5-small")
    directory = (repo / directory.expanduser()).resolve()
    for name in ("model_quantized.onnx", "tokenizer.json"):
        if not (directory / name).is_file():
            raise ValueError(f"E5 파일이 없습니다: {directory / name}. --e5-dir을 확인하세요.")
    env = {key: value for key, value in os.environ.items() if not key.startswith("OPTIDOCU_QA_")}
    env.update(OPTIDOCU_QA_RETRIEVAL_CONFIG=str(repo / CONFIG), OPTIDOCU_E5_DIR=str(directory))
    return env


def embedding_signature(repo: Path, env: dict[str, str]) -> str:
    probe = (
        "import sys; sys.path.insert(0, 'src'); "
        "from optidocu.a_pipeline.retrieval import local_embedder; "
        "m = local_embedder(); "
        "assert len(m.encode(['포장 요구'], query=True)[0]) == 384; print(m.signature)"
    )
    result = subprocess.run([sys.executable, "-c", probe], cwd=repo, env=env, check=True, stdout=subprocess.PIPE)
    signature = result.stdout.decode("utf-8").strip().splitlines()[-1]
    print(f"E5 OK (384): {signature}", flush=True)
    return signature


def run_grid(repo, out, split, configurations, env, signature):
    started = time.monotonic()
    stats = {}
    for step, name in enumerate(configurations, 1):
        elapsed = time.monotonic() - started
        eta = ""
        if step > 1:
            remaining = elapsed / (step - 1) * (len(configurations) - step + 1)
            eta = f" | 예상 완료 {(datetime.now(KST) + timedelta(seconds=remaining)):%H:%M KST}"
        print(f"[{step}/{len(configurations)}] {name}{eta}", flush=True)
        begin = time.monotonic()
        params = {"history": GRID[name], "rfq": RFQ, "both": BOTH}
        subprocess.run(
            [sys.executable, str(TOOLS / "product_hits.py"), "--split", split, "--budget", "product",
             "--no-rfq-codes", "--params", json.dumps(params), "--work", str(out / "cache"),
             "--output", str(out / f"{name}.jsonl")],
            cwd=repo, env=env, check=True,
        )
        meta = read_json(out / f"{name}.meta.json")
        if (
            meta["embedding"] != signature or meta["split"] != split or meta["questions"] != 150
            or meta["budget"] != "product" or meta["rfq_codes_in_mixed"] is not False
            or any(meta["settings"][group].get(k) != value for group, settings in params.items()
                   for k, value in settings.items())
        ):
            raise ValueError(f"{name}: 실행 설정·데이터·모델이 계획과 다릅니다.")
        stats[name] = {
            "wall_seconds": round(time.monotonic() - begin, 2),
            "query_ms": meta.get("query_ms"),
            "unreadable_files": meta.get("unreadable_files", []),
            "unmapped_chunks": meta.get("unmapped_chunks", 0),
        }
    return stats


def take_spans(hits, history_count, char_cap):
    counts = {"history": history_count, "current": 3}
    chunks = {"history": set(), "current": set()}
    selected = []
    used = 0
    for hit in hits:
        source, chunk = hit["source"], hit["chunk"]
        if chunk not in chunks[source] and len(chunks[source]) >= counts[source]:
            continue
        chunks[source].add(chunk)
        length = hit["end"] - hit["start"]
        if char_cap is not None:
            length = min(length, char_cap - used)
        if length > 0:
            selected.append({**hit, "end": hit["start"] + length})
            used += length
        if char_cap is not None and used >= char_cap:
            break
    return selected, used


def has_case_reference(question):
    text = question["question"]
    current_request = (question.get("request_id") or "").upper()
    requests = {number.upper() for number in REQUEST_NUMBER.findall(text)}
    return bool(HISTORY_CASE.search(text) or requests - {current_request})


def source_success(evaluate, question, hits, source):
    matching = [hit for hit in hits if hit["source"] == source]
    facts = [f for f in evaluate(question, matching, match="reviewed")["facts"] if source in f["sources"]]
    return bool(facts) and all(fact["found"] for fact in facts)


def score_row(evaluate, question, hits, k, char_cap):
    chosen, chars = take_spans(hits, k, char_cap)
    history = source_success(evaluate, question, chosen, "history")
    current = None
    if question["mode"] == "mixed":
        current = source_success(evaluate, question, chosen, "current")
    return {
        "id": question["id"], "case": question["case"], "mode": question["mode"],
        "case_reference": has_case_reference(question), "history": history,
        "current": current, "both": history and current if current is not None else None,
        "characters": chars,
    }


def counts(rows, field="history"):
    return {"n": len(rows), "success": sum(bool(row[field]) for row in rows)}


def metrics(rows):
    by_case = defaultdict(list)
    for row in rows:
        by_case[row["case"]].append(row)
    case_rates = [counts(group)["success"] / len(group) for group in by_case.values()]
    pure = [row for row in rows if row["mode"] == "history"]
    mixed = [row for row in rows if row["mode"] == "mixed"]
    return {
        "history": counts(pure),
        "mixed_history": counts(mixed),
        "mixed_current": counts(mixed, "current"),
        "mixed_both": counts(mixed, "both"),
        "case_reference": counts([row for row in rows if row["case_reference"]]),
        "no_case_reference": counts([row for row in rows if not row["case_reference"]]),
        "rfq_macro_history_rate": mean(case_rates),
        "worst_rfq_history_rate": min(case_rates),
        "mean_input_characters": mean(row["characters"] for row in rows),
    }


def read_benchmarks(repo, out, split, configurations):
    questions = read_jsonl(repo / DATA / split / "gold.jsonl")
    if Counter(q["mode"] for q in questions) != {"history": 50, "mixed": 50, "current": 50}:
        raise ValueError("개발 또는 검증의 세 유형별 50문항을 확인하세요.")
    expected_ids = {q["id"] for q in questions}
    if len(expected_ids) != 150:
        raise ValueError("채점 데이터에 중복 문항 ID가 있습니다.")
    evaluate = runpy.run_path(str(repo / TOOLS / "score.py"))["evaluate"]
    focused = [q for q in questions if q["mode"] in FIXED_K]
    fixed, no_cap, curve = {}, {}, []
    for name in configurations:
        raw = read_jsonl(out / f"{name}.jsonl")
        predictions = {row["id"]: row["hits"] for row in raw}
        if len(raw) != 150 or set(predictions) != expected_ids:
            raise ValueError(f"{name}: 두 조건의 문항 ID 또는 개수가 다릅니다.")
        fixed[name] = []
        no_cap[name] = []
        for mode, k_values in K_VALUES.items():
            subset = [q for q in focused if q["mode"] == mode]
            for budget in (None, CHAR_CAP):
                for k in k_values:
                    rows = [score_row(evaluate, q, predictions[q["id"]], k, budget) for q in subset]
                    curve.append({
                        "setting": name, "mode": mode, "history_k": k,
                        "char_budget": budget if budget is not None else "uncapped",
                        "n": len(rows), "history_success": counts(rows)["success"],
                        "current_success": counts(rows, "current")["success"] if mode == "mixed" else "",
                        "both_success": counts(rows, "both")["success"] if mode == "mixed" else "",
                        "mean_input_characters": round(mean(row["characters"] for row in rows), 1),
                    })
                    if k == FIXED_K[mode]:
                        (fixed if budget else no_cap)[name].extend(rows)
    return fixed, no_cap, curve


def write_curve(path: Path, curve):
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(curve[0]))
        writer.writeheader()
        writer.writerows(curve)


def choose_setting(fixed, held_cases=frozenset()):
    measures = {name: metrics([row for row in rows if row["case"] not in held_cases])
                for name, rows in fixed.items()}
    baseline = measures[BASELINE]
    protected = ("history", "mixed_history", "mixed_current", "mixed_both",
                 "case_reference", "no_case_reference")
    eligible = [
        name for name, m in measures.items()
        if all(m[field]["success"] >= baseline[field]["success"] for field in protected)
        and m["worst_rfq_history_rate"] >= baseline["worst_rfq_history_rate"]
    ]

    def priority(name):
        m = measures[name]
        return (m["rfq_macro_history_rate"], m["worst_rfq_history_rate"],
                m["mixed_both"]["success"], -m["mean_input_characters"], name == BASELINE)
    return max(eligible, key=priority), eligible, measures


def paired_results(baseline, candidate):
    pairs = {row["id"]: row for row in baseline}
    report = {}
    for key, mode, field in (("history", "history", "history"),
                             ("mixed_history", "mixed", "history"),
                             ("mixed_current", "mixed", "current"),
                             ("mixed_both", "mixed", "both")):
        rows = [row for row in candidate if row["mode"] == mode]
        report[key] = {
            "recovered_ids": sorted(row["id"] for row in rows if row[field] and not pairs[row["id"]][field]),
            "lost_ids": sorted(row["id"] for row in rows if not row[field] and pairs[row["id"]][field]),
        }
    return report


def report_cases(baseline, candidate):
    result = {}
    for case in sorted({row["case"] for row in baseline}):
        off = [row for row in baseline if row["case"] == case]
        on = [row for row in candidate if row["case"] == case]
        result[case] = {"baseline": metrics(off), "candidate": metrics(on), "changes": paired_results(off, on)}
    return result


def grouped_dev_review(fixed):
    cases = {row["case"] for row in fixed[BASELINE]}
    sibling = {"D07", "D08"} & cases
    folds = [{case} for case in sorted(cases - sibling)] + ([sibling] if sibling else [])
    baseline, out_of_fold, fold_report = [], [], []
    for held in folds:
        name, _, _ = choose_setting(fixed, held)
        off = [row for row in fixed[BASELINE] if row["case"] in held]
        on = [row for row in fixed[name] if row["case"] in held]
        baseline.extend(off)
        out_of_fold.extend(on)
        fold_report.append({
            "held_out_rfqs": sorted(held), "selected_on_other_rfqs": name,
            "baseline": metrics(off), "selected": metrics(on),
        })
    return {"baseline": metrics(baseline), "selected": metrics(out_of_fold),
            "changes": paired_results(baseline, out_of_fold), "folds": fold_report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("dev", "validation"), default="dev")
    parser.add_argument("--plan", type=Path, help="dev에서 만든 validation-plan.json")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--e5-dir", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if (args.phase == "validation") != (args.plan is not None):
        parser.error("validation 단계에서만 --plan으로 동결한 dev 계획을 지정하세요.")

    repo = args.repo.expanduser().resolve()
    stamp = datetime.now(KST).strftime("%Y%m%d-%H%M%S")
    out = (repo / (args.out or Path("artifacts/b-retrieval") / f"exp1-round2-{args.phase}-{stamp}KST")).resolve()
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"기존 결과가 있습니다. 새 --out을 지정하세요: {out}")
    for p in (CONFIG, TOOLS / "score.py", TOOLS / "product_hits.py", DATA / args.phase / "questions.jsonl"):
        if not (repo / p).is_file():
            raise ValueError(f"저장소 파일을 찾지 못했습니다: {repo / p}")
    engine = engine_signature(repo)
    env = model_environment(repo, args.e5_dir)
    signature = embedding_signature(repo, env)
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    print(f"결과 폴더: {out}", flush=True)

    if args.phase == "validation":
        plan = read_json(args.plan.expanduser())
        selected = plan["candidate"]
        if (
            plan["engine"] != engine or plan["embedding"] != signature or plan["baseline"] != BASELINE
            or selected not in GRID or plan["candidate_params"] != GRID[selected]
        ):
            raise ValueError("동결 계획과 검색 코드·모델·파라미터가 일치하는지 확인하세요.")
        configurations = list(dict.fromkeys((BASELINE, selected)))
    else:
        configurations = list(GRID)

    run_stats = run_grid(repo, out, args.phase, configurations, env, signature)
    fixed, no_cap, curve = read_benchmarks(repo, out, args.phase, configurations)
    write_curve(out / "k-curve.csv", curve)
    baseline = fixed[BASELINE]
    if args.phase == "dev":
        selected, eligible, measures = choose_setting(fixed)
        extra = {"eligible_settings": eligible, "all_fixed_budget_metrics": measures,
                 "grouped_dev_holdout": grouped_dev_review(fixed)}
        write_json(out / "validation-plan.json", {
            "engine": engine, "embedding": signature, "baseline": BASELINE,
            "candidate": selected, "candidate_params": GRID[selected],
        })
    else:
        off = [row for row in baseline if row["case"] != "E07"]
        on = [row for row in fixed[selected] if row["case"] != "E07"]
        extra = {"excluding_E07": {"baseline": metrics(off), "candidate": metrics(on),
                                   "changes": paired_results(off, on)}}

    candidate = fixed[selected]
    report = {
        "split": args.phase, "baseline_setting": BASELINE, "candidate_setting": selected,
        "char_budget": CHAR_CAP, "fixed_history_k": FIXED_K, "fixed_mixed_rfq_k": 3,
        "baseline": metrics(baseline), "candidate": metrics(candidate),
        "no_char_cap": {"baseline": metrics(no_cap[BASELINE]), "candidate": metrics(no_cap[selected])},
        "changes": paired_results(baseline, candidate), "by_rfq": report_cases(baseline, candidate),
        "elapsed_seconds": round(time.monotonic() - started, 2), "run_stats": run_stats, **extra,
    }
    write_json(out / f"{args.phase}-report.json", report)
    print(json.dumps({key: report[key] for key in ("baseline_setting", "candidate_setting", "baseline",
                                                   "candidate", "elapsed_seconds")}, ensure_ascii=False, indent=2))
    print(f"완료: {datetime.now(KST):%Y-%m-%d %H:%M:%S KST} | {out}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"모델 준비 또는 검색이 종료 코드 {exc.returncode}로 실패했습니다. 위 로그를 확인하세요.") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc)) from None

