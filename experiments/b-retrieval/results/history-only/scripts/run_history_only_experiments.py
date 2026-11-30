#!/usr/bin/env python3
"""OptiDocu job 1: ranking weights and candidate structure on history-only questions."""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import runpy
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean

import run_history_experiment_round2 as shared


BASELINE = "baseline"
PRIMARY_K = 6
K_CURVE = (1, 3, 4, 6, 8, 12, 16)
HISTORY = shared.history_parameters(400, 0, 20, (1, 1, 1))
WEIGHTS = {
    BASELINE: (1, 1, 1),
    "dense-1.5": (1.5, 1, 1),
    "sparse-0.5": (1, 0.5, 1),
    "sparse-1.5": (1, 1.5, 1),
    "sparse-2": (1, 2, 1),
    "code-0.5": (1, 1, 0.5),
    "code-1.5": (1, 1, 1.5),
    "code-2": (1, 1, 2),
    "text-heavy": (1.5, 1.5, 0.5),
    "lexical-code": (1, 1.5, 1.5),
}
STRUCTURE = {
    BASELINE: ({}, 0),
    "document-max-1": ({"per_document": 1}, 0),
    "document-max-2": ({"per_document": 2}, 0),
    "document-max-3": ({"per_document": 3}, 0),
    "atomic-table-400": ({"table_atomic": True, "table_max_chars": 400}, 0),
    "atomic-table-800": ({"table_atomic": True, "table_max_chars": 800}, 0),
    "atomic-table-1600": ({"table_atomic": True, "table_max_chars": 1600}, 0),
    "global-only": ({"case_focus": False}, 0),
    "one-slot-outside-named": ({}, 1),
    "two-slots-outside-named": ({}, 2),
}


def configurations(experiment):
    if experiment == "weights":
        return {name: {"history": shared.history_parameters(400, 0, 20, weights), "outside_slots": 0}
                for name, weights in WEIGHTS.items()}
    return {name: {"history": {**HISTORY, **changes}, "outside_slots": slots}
            for name, (changes, slots) in STRUCTURE.items()}


def identity(hit):
    return tuple((row["source"], row["locator"]) for row in hit["members"])


def reserve_global(ranked, global_ranked, named, slots):
    """Fill a small part of the top six with candidates outside explicitly named cases."""
    already_selected = {identity(hit) for hit in ranked[:PRIMARY_K]}
    additions = []
    for hit in global_ranked:
        key = identity(hit)
        if hit.get("case_id") not in named and key not in already_selected:
            additions.append(hit)
            already_selected.add(key)
            if len(additions) == slots:
                break
    keep = PRIMARY_K - len(additions)
    moved = {identity(hit) for hit in additions}
    return [*ranked[:keep], *additions,
            *(hit for hit in ranked[keep:] if identity(hit) not in moved)]


def worker(slots, args):
    tool = Path.cwd() / shared.TOOLS / "product_hits.py"
    spec = importlib.util.spec_from_file_location("history_only_product_hits", tool)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if slots:
        original = module.retrieve

        def retrieve(**options):
            default = original(**options)
            if options["scope"] != "history":
                return default
            named = set(options["index"].named_cases(options["company"], options["division"], options["query"],
                                                    as_of=options["reading"].as_of))
            if not named:
                return default
            global_settings = module.merge(options["settings"], {"history": {"case_focus": False}},
                                           source="history-only experiment")
            broad = original(**{**options, "settings": global_settings, "history_top_k": 32})
            return {**default, "history": reserve_global(default["history"], broad["history"], named, slots)}

        module.retrieve = retrieve
    return module.main(args)


def stage_questions(repo, split, out):
    original = repo / shared.DATA / split
    gold = [q for q in shared.read_jsonl(original / "gold.jsonl") if q["mode"] == "history"]
    inputs = [q for q in shared.read_jsonl(original / "questions.jsonl") if q["mode"] == "history"]
    expected = {q["id"]: q["case"] for q in gold}
    if len(gold) != 50 or len(inputs) != 50 or len(expected) != 50 or expected != {q["id"]: q["case"] for q in inputs}:
        raise ValueError("과거 이력 단독 문항과 정답 ID 50개가 일치하는지 확인하세요.")
    staged = out / "input" / split
    staged.mkdir(parents=True)
    shutil.copyfile(original / "corpus.json", staged / "corpus.json")
    (staged / "questions.jsonl").write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in inputs), encoding="utf-8")
    return gold, set(expected)


def retrieve(repo, out, split, name, setting, env, model, expected):
    path = out / "ranks" / f"{name}.jsonl"
    params = {"history": setting["history"], "rfq": shared.RFQ, "both": shared.BOTH}
    started = time.monotonic()
    subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", str(setting["outside_slots"]),
                    "--split", split, "--data-root", str(out / "input"), "--budget", "product", "--no-rfq-codes",
                    "--params", json.dumps(params), "--work", str(out / "cache"), "--output", str(path)],
                   cwd=repo, env=env, check=True)
    rows = shared.read_jsonl(path)
    meta = shared.read_json(path.with_suffix(".meta.json"))
    if (len(rows) != 50 or {row["id"] for row in rows} != expected or meta["questions"] != 50
            or meta["embedding"] != model or meta["split"] != split or meta["budget"] != "product"
            or any(meta["settings"]["history"].get(k) != v for k, v in setting["history"].items())):
        raise ValueError(f"{name}: 검색 결과의 문항·모델·설정이 실행 계획과 일치하지 않습니다.")
    stats = {key: meta.get(key) for key in ("commit", "query_ms", "unreadable_files", "unmapped_chunks")}
    stats["wall_seconds"] = round(time.monotonic() - started, 2)
    return {r["id"]: r["hits"] for r in rows}, stats


def score(evaluate, gold, rankings):
    rows = []
    for q in gold:
        hits = rankings[q["id"]]
        curves = {}
        for k in K_CURVE:
            clipped, used = shared.take_spans(hits, k, shared.CHAR_CAP)
            full, _ = shared.take_spans(hits, k, None)
            curves[k] = {"capped": shared.source_success(evaluate, q, clipped, "history"),
                         "uncapped": shared.source_success(evaluate, q, full, "history"), "characters": used}
        six = curves[PRIMARY_K]
        reason = None
        if not six["capped"]:
            if six["uncapped"]:
                reason = "character_cap"
            elif curves[16]["uncapped"]:
                reason = "rank_below_six"
            else:
                paths = {h["path"] for h in hits}
                label_paths = {e["path"] for e in q["evidence"].values() if e["source"] == "history"}
                reason = "file_present_span_missing" if paths & label_paths else "gold_file_missing_at_16"
        rows.append({"id": q["id"], "case": q["case"], "case_reference": shared.has_case_reference(q),
                     "complete": six["capped"], "characters": six["characters"], "miss_stage": reason, "k": curves})
    return rows


def compare(baseline, candidate):
    reference = {r["id"]: r["complete"] for r in baseline}
    return {
        "n": len(candidate), "complete": sum(r["complete"] for r in candidate),
        "recovered": sorted(r["id"] for r in candidate if r["complete"] and not reference[r["id"]]),
        "lost": sorted(r["id"] for r in candidate if not r["complete"] and reference[r["id"]]),
        "mean_characters": round(mean(r["characters"] for r in candidate), 2),
        "case_reference": {"n": sum(r["case_reference"] for r in candidate),
                           "complete": sum(r["complete"] and r["case_reference"] for r in candidate)},
        "no_case_reference": {"n": sum(not r["case_reference"] for r in candidate),
                              "complete": sum(r["complete"] and not r["case_reference"] for r in candidate)},
    }


def shortlist(rows):
    baseline = rows[BASELINE]
    summary = {name: compare(baseline, items) for name, items in rows.items()}
    eligible = [name for name, metrics in summary.items() if not metrics["lost"]]

    def priority(name):
        by_k = [sum(row["k"][k]["capped"] for row in rows[name]) for k in (4, 3, 1)]
        return (summary[name]["complete"], *by_k, name == BASELINE, -summary[name]["mean_characters"])

    return max(eligible, key=priority), summary


def grouped_check(rows):
    base = rows[BASELINE]
    cases = {row["case"] for row in base}
    related = cases & {"D07", "D08"}
    folds = [{case} for case in sorted(cases - related)] + ([related] if related else [])
    kept, details = [], []
    for held in folds:
        train = {name: [r for r in group if r["case"] not in held] for name, group in rows.items()}
        if not train[BASELINE]:
            continue
        candidate, _ = shortlist(train)
        baseline = [r for r in base if r["case"] in held]
        tested = [r for r in rows[candidate] if r["case"] in held]
        kept.extend(tested)
        details.append({"held_rfqs": sorted(held), "selected": candidate, **compare(baseline, tested)})
    return {"folds": details, "held_total": compare(base, kept) if kept else None}


def write_curve(path, rows):
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(("setting", "top_k", "n", "complete_capped", "complete_uncapped", "mean_characters"))
        for name, group in rows.items():
            for k in K_CURVE:
                curve = [row["k"][k] for row in group]
                writer.writerow((name, k, len(curve), sum(r["capped"] for r in curve), sum(r["uncapped"] for r in curve),
                                 round(mean(r["characters"] for r in curve), 2)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", choices=("weights", "structure"), required=True)
    parser.add_argument("--phase", choices=("dev", "validation", "final"), default="dev")
    parser.add_argument("--plan", type=Path, help="같은 실험의 개발셋 동결 계획")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--e5-dir", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if (args.phase != "dev") != (args.plan is not None):
        parser.error("validation 또는 final에서 같은 실험의 동결 계획을 --plan으로 지정하세요.")
    repo = args.repo.expanduser().resolve()
    experiment = args.experiment
    settings = configurations(experiment)
    evaluate = runpy.run_path(str(repo / shared.TOOLS / "score.py"))["evaluate"]
    engine = hashlib.sha256(Path(__file__).read_bytes() + bytes.fromhex(shared.engine_signature(repo))).hexdigest()
    env = shared.model_environment(repo, args.e5_dir)
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
    model = shared.embedding_signature(repo, env)
    candidates = list(settings)
    frozen = None
    if args.phase != "dev":
        plan = shared.read_json(args.plan.expanduser())
        frozen = plan["candidate"]
        if (plan["experiment"] != experiment or plan["engine"] != engine or plan["embedding"] != model
                or frozen not in settings or plan["candidate_setting"] != settings[frozen]):
            raise ValueError("동결 계획과 실험·코드·모델·설정이 일치하지 않습니다.")
        candidates = list(dict.fromkeys((BASELINE, frozen)))

    stamp = datetime.now(shared.KST).strftime("%Y%m%d-%H%M%S")
    location = args.out or Path("artifacts/b-retrieval") / f"exp1-history-only-{experiment}-{args.phase}-{stamp}KST"
    out = (repo / location.expanduser()).resolve()
    out.mkdir(parents=True, exist_ok=False)
    print(f"결과 폴더 | {out}", flush=True)
    gold, ids = stage_questions(repo, args.phase, out)
    start = time.monotonic()
    rows, run_stats = {}, {}
    for step, name in enumerate(candidates, 1):
        print(f"[{step}/{len(candidates)}] 시작 | {name}", flush=True)
        raw, run_stats[name] = retrieve(repo, out, args.phase, name, settings[name], env, model, ids)
        rows[name] = score(evaluate, gold, raw)
        total = sum(r["complete"] for r in rows[name])
        eta = datetime.now(shared.KST) + timedelta(seconds=(time.monotonic() - start) / step * (len(candidates) - step))
        print(f"[{step}/{len(candidates)}] 과거 단독 {total}/50 | 예상 종료 {eta:%H:%M:%S KST}", flush=True)

    selected, results = shortlist(rows)
    selected = selected if args.phase == "dev" else frozen
    baseline = rows[BASELINE]
    candidate = rows[selected]
    report = {"experiment": experiment, "phase": args.phase, "engine": engine, "embedding": model,
              "primary_top_k": PRIMARY_K, "char_cap": shared.CHAR_CAP, "candidate": selected,
              "results": results, "settings": {name: settings[name] for name in rows}, "run_stats": run_stats,
              "by_rfq": {case: compare(baseline, [r for r in candidate if r["case"] == case])
                         for case in sorted({r["case"] for r in candidate})}}
    if args.phase == "dev":
        report["grouped_dev_holdout"] = grouped_check(rows)
        shared.write_json(out / "validation-plan.json", {"experiment": experiment, "engine": engine, "embedding": model,
                                                          "candidate": selected, "candidate_setting": settings[selected]})
    elif any(r["case"] == "E07" for r in candidate):
        report["excluding_E07"] = compare(baseline, [r for r in candidate if r["case"] != "E07"])
    write_curve(out / "k-curve.csv", rows)
    shared.write_json(out / "paired-diagnostics.json", rows)
    report["elapsed_seconds"] = round(time.monotonic() - start, 2)
    shared.write_json(out / f"{args.phase}-report.json", report)
    print(f"과거 단독 | {results[BASELINE]['complete']}/50 → {results[selected]['complete']}/50 | {selected}", flush=True)
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        raise SystemExit(worker(int(sys.argv[2]), sys.argv[3:]))
    try:
        result = main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"검색 또는 모델 준비 실패 | 종료 코드 {exc.returncode}") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc)) from None
    print(f"과거 단독 실험 완료 | {datetime.now(shared.KST):%Y-%m-%d %H:%M:%S KST} | {result}", flush=True)
