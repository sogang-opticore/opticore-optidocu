#!/usr/bin/env python3
"""Evaluate conditional case routing on all 50 past-history-only questions."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import runpy
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import run_history_two_misses as diagnosis


document = diagnosis.document
previous = diagnosis.previous
shared = diagnosis.shared
BASELINE = "sparse-2"
CANDIDATE = "unique-case-with-revision"
CASE_LABEL = re.compile(r"(?<![a-z0-9])(?:h\d{2,}|req-[a-z0-9]+-\d{4}-\d+)(?![a-z0-9])", re.I)


def choose_case(options, parse_header, identifiers, repo):
    query = options["query"]
    if CASE_LABEL.search(query):
        return None, [], "explicit_case_reference", []

    product_codes = [code for code in identifiers(query) if not code.startswith("req-") and "/" not in code]
    qualified = [code for code in product_codes if diagnosis.revision(query, code)]
    if not qualified or len(set(diagnosis._MONTH.findall(query))) != 1:
        return None, [], "missing_or_ambiguous_month_part_revision", []

    index = options["index"]
    company, division = options["company"], options["division"]
    as_of = options["reading"].as_of
    if index.named_cases(company, division, query, as_of=as_of):
        return None, [], "existing_case_focus", []

    rows = index.records(company, division, as_of=as_of, department=options["department"])

    def relevant_identifiers(text):
        return qualified if text == query else identifiers(text)

    target, candidates = diagnosis.automatic_case(query, rows, parse_header, relevant_identifiers, repo)
    if target is None:
        reason = "multiple_matching_cases" if candidates else "no_matching_case"
        return None, candidates, reason, []
    return target, candidates, "routed", [row for row in rows if row.get("case_id") == target]


def complete_prefix(scoped, original, options):
    if len(scoped) >= previous.PRIMARY_K:
        return scoped
    seen = {previous.identity(hit) for hit in scoped}
    fallback = original(**options)["history"]
    return [*scoped, *(hit for hit in fallback if previous.identity(hit) not in seen)]


def worker(mode, trace_path, args):
    repo = Path.cwd()
    path = repo / shared.TOOLS / "product_hits.py"
    spec = importlib.util.spec_from_file_location("history_routing_product_hits", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    traces = []
    if mode == CANDIDATE:
        from optidocu.a_pipeline.retrieval import identifiers
        from optidocu.ingestion.header import parse_header

        @lru_cache(maxsize=256)
        def cached_header(lines):
            return parse_header(list(lines))

        original = module.retrieve

        def retrieve(**options):
            if options["scope"] != "history":
                return original(**options)
            target, candidates, reason, records = choose_case(
                options, lambda lines: cached_header(tuple(lines)), identifiers, repo)
            trace = {"rfq_case": options["division"], "status": reason, "selected_past_case": target,
                     "matching_past_cases": candidates, "case_file_count": len({row["source"] for row in records}),
                     "case_chunk_count": None, "fallback_to_fill_top6": False}
            traces.append(trace)
            if not records:
                return original(**options)
            settings = module.merge(options["settings"], {"history": {"case_focus": False}}, source="case routing")
            found = original(**{**options, "settings": settings, "index": document.DocumentView(options["index"], records)})
            chunks = found["history"]
            trace["case_chunk_count"] = len(chunks)
            trace["fallback_to_fill_top6"] = len(chunks) < previous.PRIMARY_K
            return {**found, "history": complete_prefix(chunks, original, options)}

        module.retrieve = retrieve

    status = module.main(args)
    shared.write_json(Path(trace_path), traces)
    return status


def run(repo, out, name, phase, env, signature, ids, history):
    ranks = out / "ranks"
    path = ranks / f"{name}.jsonl"
    trace_path = ranks / f"{name}.routing.json"
    params = {"history": history, "rfq": shared.RFQ, "both": shared.BOTH}
    subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", name, str(trace_path),
                    "--split", phase, "--data-root", str(out / "input"), "--budget", "product", "--no-rfq-codes",
                    "--params", json.dumps(params), "--work", str(out / "cache"), "--output", str(path)],
                   cwd=repo, env=env, check=True)
    rows = shared.read_jsonl(path)
    meta = shared.read_json(path.with_suffix(".meta.json"))
    if (len(rows) != 50 or {r["id"] for r in rows} != ids or meta["questions"] != 50 or meta["split"] != phase
            or meta["embedding"] != signature or meta["budget"] != "product"
            or any(meta["settings"]["history"].get(k) != v for k, v in history.items())):
        raise ValueError(f"{name}: 검색 결과의 데이터, 모델 또는 파라미터가 계획과 일치하지 않습니다.")
    traces = shared.read_json(trace_path)
    if name == CANDIDATE and len(traces) != len(rows):
        raise ValueError("과거 사례 선택 기록과 제출된 문항 수가 일치하지 않습니다.")
    return {r["id"]: r["hits"] for r in rows}, dict(zip((r["id"] for r in rows), traces)), meta


def section(baseline, candidate):
    return {"baseline_complete": sum(row["complete"] for row in baseline), **previous.compare(baseline, candidate)} if candidate else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("dev", "validation", "final"), default="dev")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--e5-dir", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if (args.phase != "dev") != (args.plan is not None):
        parser.error("validation 또는 final에서는 같은 실험의 개발 동결 계획을 --plan으로 지정하세요.")
    repo = args.repo.expanduser().resolve()
    evaluate = runpy.run_path(str(repo / shared.TOOLS / "score.py"))["evaluate"]
    files = (Path(__file__), Path(diagnosis.__file__), Path(document.__file__), Path(previous.__file__))
    engine = hashlib.sha256(b"".join(path.read_bytes() for path in files)
                            + bytes.fromhex(shared.engine_signature(repo))).hexdigest()
    env = shared.model_environment(repo, args.e5_dir)
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
    signature = shared.embedding_signature(repo, env)
    history = {**previous.HISTORY, "sparse_weight": 2}
    plan = {"engine": engine, "embedding": signature, "history": history, "policy": CANDIDATE}
    if args.plan and shared.read_json(args.plan.expanduser()) != plan:
        raise ValueError("동결한 정책·코드·모델과 현재 환경이 일치하지 않습니다.")
    stamp = datetime.now(shared.KST).strftime("%Y%m%d-%H%M%S")
    destination = args.out or Path("artifacts/b-retrieval") / f"exp1-history-case-routing-{args.phase}-{stamp}KST"
    out = (repo / destination.expanduser()).resolve()
    out.mkdir(parents=True, exist_ok=False)
    print(f"결과 폴더 | {out}", flush=True)
    gold, ids = previous.stage_questions(repo, args.phase, out)
    stats, runs, scored = {}, {}, {}
    start = time.monotonic()
    for step, name in enumerate((BASELINE, CANDIDATE), 1):
        print(f"[{step}/2] 시작 | {name}", flush=True)
        raw, traces, meta = run(repo, out, name, args.phase, env, signature, ids, history)
        stats[name] = {key: meta.get(key) for key in ("commit", "query_ms", "unreadable_files", "unmapped_chunks")}
        runs[name] = raw
        scored[name] = previous.score(evaluate, gold, raw)
        print(f"[{step}/2] 과거 단독 {sum(r['complete'] for r in scored[name])}/50", flush=True)
    baseline, candidate = scored[BASELINE], scored[CANDIDATE]
    for row in baseline:
        if row["case"] != traces[row["id"]]["rfq_case"]:
            raise ValueError("사례 선택 기록과 문항 RFQ가 일치하지 않습니다.")
    routed = {key for key, value in traces.items() if value["status"] == "routed"}
    unexpected = sorted(key for key in ids - routed if runs[BASELINE][key] != runs[CANDIDATE][key])
    totals = section(baseline, candidate)
    report = {
        "phase": args.phase, "engine": engine, "embedding": signature, "top_k": previous.PRIMARY_K,
        "char_cap": shared.CHAR_CAP, "metrics": totals, "route_status_counts": dict(Counter(r["status"] for r in traces.values())),
        "routed_ids": sorted(routed), "unchanged_path_rank_disagreements": unexpected,
        "routed_questions": section([r for r in baseline if r["id"] in routed], [r for r in candidate if r["id"] in routed]),
        "by_rfq": {case: section([r for r in baseline if r["case"] == case], [r for r in candidate if r["case"] == case])
                   for case in sorted({r["case"] for r in baseline})}, "run_stats": stats,
    }
    if args.phase == "dev":
        targets = diagnosis.TARGETS
        report["excluding_two_targeted_questions"] = section([r for r in baseline if r["id"] not in targets],
                                                           [r for r in candidate if r["id"] not in targets])
        shared.write_json(out / "validation-plan.json", plan)
    elif any(r["case"] == "E07" for r in baseline):
        report["excluding_E07"] = section([r for r in baseline if r["case"] != "E07"],
                                          [r for r in candidate if r["case"] != "E07"])
    shared.write_json(out / "routing-decisions.json", traces)
    shared.write_json(out / "paired-diagnostics.json", scored)
    report["elapsed_seconds"] = round(time.monotonic() - start, 2)
    shared.write_json(out / f"{args.phase}-report.json", report)
    print(f"과거 단독 | {totals['baseline_complete']}/50 → {totals['complete']}/50"
          f" | 회복 {len(totals['recovered'])} | 손실 {len(totals['lost'])}", flush=True)
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        raise SystemExit(worker(sys.argv[2], sys.argv[3], sys.argv[4:]))
    try:
        result = main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"검색 또는 모델 준비 실패 | 종료 코드 {exc.returncode}") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc)) from None
    print(f"전체 과거 사례 선택 실험 완료 | {datetime.now(shared.KST):%Y-%m-%d %H:%M:%S KST} | {result}", flush=True)
