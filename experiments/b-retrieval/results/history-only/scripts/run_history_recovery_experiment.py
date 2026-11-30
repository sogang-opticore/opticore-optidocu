#!/usr/bin/env python3
"""OptiDocu Task 5 / job 1: recover missing historical evidence."""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import re
import runpy
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean

import run_history_experiment_round2 as shared


BASELINE = "round2-candidate"
HISTORY = shared.history_parameters(400, 0, 20, (1, 1, 1))
SETTINGS = {
    BASELINE: ("full", False, 0),
    "past-clause": ("clause", False, 0),
    "past-clause-reserve": ("reserve", False, 0),
    "document-metadata": ("full", True, 0),
    "metadata-and-clause": ("clause", True, 0),
    "metadata-and-reserve": ("reserve", True, 0),
    "max-two-per-document": ("full", False, 2),
}

_BOUNDARY = re.compile(r"(?<=[?!.。！？])\s+|\s+(?:그리고|반면|아울러|한편)\s+")
_CURRENT = re.compile(r"이번|금번|현재|이\s*RFQ|\b(?:current|this RFQ)\b", re.I)
_PAST = re.compile(r"과거|예전|지난|이전|당시|\b(?:past|previous|historical)\b", re.I)
_HEADER_FIELDS = frozenset({
    "문서번호", "문서번호·개정", "개정", "요청번호", "요청번호·개정", "요청개정",
    "대상", "적용 대상", "요청행·대상", "효력", "효력 시작", "효력 종료", "효력 종료(미포함)",
})


def past_clause(question):
    """Keep past clauses only when current and past requests have clear boundaries."""
    parts = [s.strip() for s in _BOUNDARY.split(question) if s.strip()]
    if len(parts) < 2:
        return question
    past, dropped = [], []
    for part in parts:
        has_past = bool(shared.HISTORY_CASE.search(part) or _PAST.search(part)
                        or (shared.REQUEST_NUMBER.search(part) and not _CURRENT.search(part)))
        if has_past:
            if _CURRENT.search(part):
                return question
            past.append(part)
        else:
            dropped.append(part)
    if past and dropped and all(_CURRENT.search(part) for part in dropped):
        return " ".join(past)
    return question


def passage_identity(hit):
    return tuple((member["source"], member["locator"]) for member in hit["members"])


def reserve_one(full, alternate, limit):
    """Preserve the first two past results and give one mixed slot to the clause query."""
    keep = {passage_identity(hit) for hit in full[:3]}
    extra = next((hit for hit in alternate[:3] if passage_identity(hit) not in keep), None)
    if extra is None or len(full) < 2:
        return full
    identity = passage_identity(extra)
    return [*full[:2], extra, *(hit for hit in full[2:] if passage_identity(hit) != identity)][:limit]


def metadata_records(original, content, info, parse_header, cells):
    records = original(content, info)
    if Path(info["source"]).suffix.lower() not in (".md", ".markdown"):
        return records
    lines = content.decode("utf-8-sig").splitlines()
    header = parse_header(lines)
    if not header.fields or not records:
        return records
    prototype = records[0]
    known = {record.locator.split()[0] for record in records}
    additions = []
    for number, line in enumerate(lines[:header.end_line], 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("|"):
            keys = cells(stripped)[:1]
        else:
            keys = [segment.split(":", 1)[0].strip() for segment in stripped.split(" · ") if ":" in segment]
        location = f"L{number}"
        if location not in known and _HEADER_FIELDS.intersection(keys):
            values = prototype.model_dump()
            values.update(locator=location, title=f"{header.title or prototype.doc_id} / 문서 정보",
                          text=stripped, piece="paragraph")
            additions.append(type(prototype).model_validate(values))
    return records + additions


def product_worker(setting, args):
    query_mode, metadata, _ = SETTINGS[setting]
    tool = Path.cwd() / shared.TOOLS / "product_hits.py"
    spec = importlib.util.spec_from_file_location("optidocu_experiment_product_hits", tool)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if metadata:
        from optidocu.ingestion.header import parse_header
        from optidocu.ingestion.tables import cells

        original = module._file_records

        def load(content, info):
            return metadata_records(original, content, info, parse_header, cells)

        module._file_records = load

    if query_mode != "full":
        original_retrieve = module.retrieve

        def retrieve(**options):
            # product_hits --no-rfq-codes sets history_top_k only in the history leg of mixed questions.
            limit = options.get("history_top_k")
            if options["scope"] != "history" or limit is None:
                return original_retrieve(**options)
            previous = options["reading"]
            focused = past_clause(options["query"])
            if focused == options["query"]:
                return original_retrieve(**options)
            moment = datetime.fromisoformat(previous.as_of)
            reading = module.interpret(focused, now=moment, as_of=moment, scope="history")
            alternative = original_retrieve(**{**options, "query": reading.question, "reading": reading,
                                                "lexical": module.content_terms(reading.question) | set(reading.codes)})
            if query_mode == "clause":
                return alternative
            full = original_retrieve(**options)
            return {**full, "history": reserve_one(full["history"], alternative["history"], limit)}

        module.retrieve = retrieve
    return module.main(args)


def rank(repo, out, name, split, env, signature, expected):
    _, metadata, document_cap = SETTINGS[name]
    params = {"history": {**HISTORY, "per_document": document_cap}, "rfq": shared.RFQ, "both": shared.BOTH}
    destination = out / "ranks" / f"{name}.jsonl"
    work = out / ("cache-metadata" if metadata else "cache-original")
    subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", name,
                    "--split", split, "--budget", "product", "--no-rfq-codes", "--params", json.dumps(params),
                    "--work", str(work), "--output", str(destination)], cwd=repo, env=env, check=True)
    rows = shared.read_jsonl(destination)
    meta = shared.read_json(destination.with_suffix(".meta.json"))
    if (len(rows) != len(expected) or {row["id"] for row in rows} != expected or meta["embedding"] != signature
            or meta["split"] != split or meta["questions"] != len(expected) or meta["budget"] != "product"
            or meta["rfq_codes_in_mixed"] is not False
            or any(meta["settings"][group].get(key) != value for group, values in params.items()
                   for key, value in values.items())):
        raise ValueError(f"{name} 검색 결과의 문항·모델·설정이 실행 계획과 일치하지 않습니다.")
    return {r["id"]: r["hits"] for r in rows}, meta


def diagnose(evaluate, question, hits):
    k = shared.FIXED_K[question["mode"]]
    clipped, used = shared.take_spans(hits, k, shared.CHAR_CAP)
    success = shared.source_success(evaluate, question, clipped, "history")
    uncapped, _ = shared.take_spans(hits, k, None)
    deeper = [hit for hit in hits if hit["source"] == "history" and hit["end"] > hit["start"]]
    first_k = None
    stage = None
    if not success:
        if shared.source_success(evaluate, question, deeper, "history"):
            stage = ("character_cap" if shared.source_success(evaluate, question, uncapped, "history")
                     else "past_rank_below_cutoff")
            chunks = list(dict.fromkeys(hit["chunk"] for hit in deeper))
            for depth, chunk in enumerate(chunks, 1):
                if shared.source_success(evaluate, question, [h for h in deeper if h["chunk"] <= chunk], "history"):
                    first_k = depth
                    break
        else:
            retrieved_files = {hit["path"] for hit in deeper}
            gold_files = {span["path"] for span in question["evidence"].values() if span["source"] == "history"}
            stage = "file_present_span_missing" if retrieved_files & gold_files else "gold_file_absent_at_16"
    return {"id": question["id"], "case": question["case"], "mode": question["mode"],
            "case_reference": shared.has_case_reference(question), "history": success,
            "characters": used, "miss_stage": stage, "first_uncapped_k": first_k}


def summarize(rows):
    def count(subset):
        return {"success": sum(r["history"] for r in subset), "n": len(subset)}

    result = {mode: count([r for r in rows if r["mode"] == mode]) for mode in ("history", "mixed")}
    result["total"] = count(rows)
    result["with_case_reference"] = count([r for r in rows if r["case_reference"]])
    result["without_case_reference"] = count([r for r in rows if not r["case_reference"]])
    result["mean_characters"] = round(mean(r["characters"] for r in rows), 2)
    return result


def compare(baseline, candidate):
    before = {row["id"]: row["history"] for row in baseline}
    return {
        "metrics": summarize(candidate),
        "recovered": sorted(row["id"] for row in candidate if row["history"] and not before[row["id"]]),
        "lost": sorted(row["id"] for row in candidate if before[row["id"]] and not row["history"]),
    }


def choose(rows_by_setting):
    baseline = rows_by_setting[BASELINE]
    outcomes = {name: compare(baseline, rows) for name, rows in rows_by_setting.items()}
    eligible = [name for name, result in outcomes.items() if result["recovered"] and not result["lost"]]
    selected = max(eligible, key=lambda name: (len(outcomes[name]["recovered"]),
                                               -outcomes[name]["metrics"]["mean_characters"])) if eligible else BASELINE
    return selected, outcomes


def group_checks(rows_by_setting):
    baseline = rows_by_setting[BASELINE]
    all_cases = {r["case"] for r in baseline}
    related = all_cases & {"D07", "D08"}
    folds = [{case} for case in sorted(all_cases - related)] + ([related] if related else [])
    result, held_rows = [], []
    for held in folds:
        train = {name: [r for r in rows if r["case"] not in held] for name, rows in rows_by_setting.items()}
        if not train[BASELINE]:
            continue
        selected, _ = choose(train)
        base = [r for r in baseline if r["case"] in held]
        candidate = [r for r in rows_by_setting[selected] if r["case"] in held]
        held_rows.extend(candidate)
        result.append({"held_rfqs": sorted(held), "selected": selected, **compare(base, candidate)})
    return {"folds": result, "all_held_questions": compare(baseline, held_rows) if held_rows else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("dev", "validation"), default="dev")
    parser.add_argument("--plan", type=Path, help="이 스크립트의 dev에서 만든 validation-plan.json")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--e5-dir", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if (args.phase == "validation") != (args.plan is not None):
        parser.error("validation에서만 과거 미회수 실험의 동결 계획을 --plan으로 지정하세요.")
    repo = args.repo.expanduser().resolve()
    data = repo / shared.DATA / args.phase
    gold = shared.read_jsonl(data / "gold.jsonl")
    ids = {q["id"] for q in gold}
    if len(gold) != 150 or len(ids) != 150 or Counter(q["mode"] for q in gold) != {"history": 50, "mixed": 50, "current": 50}:
        raise ValueError("라벨이 있는 세 유형별 50문항을 확인하세요.")
    questions = [q for q in gold if q["mode"] in shared.FIXED_K]
    evaluate = runpy.run_path(str(repo / shared.TOOLS / "score.py"))["evaluate"]
    engine = hashlib.sha256(Path(__file__).read_bytes() + bytes.fromhex(shared.engine_signature(repo))).hexdigest()
    env = shared.model_environment(repo, args.e5_dir)
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    signature = shared.embedding_signature(repo, env)
    started = time.monotonic()
    if args.phase == "dev":
        names, frozen = list(SETTINGS), None
    else:
        plan = shared.read_json(args.plan.expanduser())
        frozen = plan["candidate"]
        if (plan["engine"] != engine or plan["embedding"] != signature or plan["baseline"] != BASELINE
                or frozen not in SETTINGS or plan["candidate_setting"] != list(SETTINGS[frozen])):
            raise ValueError("동결 계획과 실행 코드·모델·설정이 일치하지 않습니다.")
        names = list(dict.fromkeys((BASELINE, frozen)))

    stamp = datetime.now(shared.KST).strftime("%Y%m%d-%H%M%S")
    location = args.out or Path("artifacts/b-retrieval") / f"exp1-history-recovery-{args.phase}-{stamp}KST"
    out = (repo / location.expanduser()).resolve()
    out.mkdir(parents=True, exist_ok=False)
    print(f"결과 폴더 | {out}", flush=True)
    rows_by_setting, metadata = {}, {}
    for index, name in enumerate(names, 1):
        print(f"[{index}/{len(names)}] 시작 | {name}", flush=True)
        raw, meta = rank(repo, out, name, args.phase, env, signature, ids)
        metadata[name] = {key: meta.get(key) for key in ("commit", "query_ms", "unreadable_files", "unmapped_chunks")}
        rows = [diagnose(evaluate, q, raw[q["id"]]) for q in questions]
        rows_by_setting[name] = rows
        m = summarize(rows)
        elapsed = time.monotonic() - started
        eta = datetime.now(shared.KST) + timedelta(seconds=elapsed / index * (len(names) - index))
        print(f"[{index}/{len(names)}] 과거 단독 {m['history']['success']}/50 | 혼합의 과거 {m['mixed']['success']}/50"
              f" | 예상 종료 {eta:%H:%M:%S KST}", flush=True)

    selected, outcomes = choose(rows_by_setting)
    candidate = selected if args.phase == "dev" else frozen
    baseline_rows = rows_by_setting[BASELINE]
    report = {"phase": args.phase, "engine": engine, "embedding": signature, "baseline": BASELINE,
              "candidate": candidate, "char_cap": shared.CHAR_CAP, "fixed_history_k": shared.FIXED_K,
              "fixed_mixed_rfq_k": 3, "baseline_misses": [r for r in baseline_rows if not r["history"]],
              "results": outcomes, "settings": {n: list(SETTINGS[n]) for n in names}, "run_metadata": metadata}
    if args.phase == "dev":
        report["grouped_dev_holdout"] = group_checks(rows_by_setting)
        shared.write_json(out / "validation-plan.json", {"engine": engine, "embedding": signature,
                                                          "baseline": BASELINE, "candidate": candidate,
                                                          "candidate_setting": SETTINGS[candidate]})
    if args.phase == "validation" and any(r["case"] == "E07" for r in baseline_rows):
        report["excluding_E07"] = compare([r for r in baseline_rows if r["case"] != "E07"],
                                            [r for r in rows_by_setting[candidate] if r["case"] != "E07"])
    shared.write_json(out / "paired-diagnostics.json", rows_by_setting)
    with (out / "history-results.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(("setting", "history_complete", "mixed_history_complete", "total_complete", "recovered", "lost",
                         "mean_characters"))
        for name, result in outcomes.items():
            m = result["metrics"]
            writer.writerow((name, m["history"]["success"], m["mixed"]["success"], m["total"]["success"],
                             len(result["recovered"]), len(result["lost"]), m["mean_characters"]))
    report["elapsed_seconds"] = round(time.monotonic() - started, 2)
    shared.write_json(out / f"{args.phase}-report.json", report)
    before = outcomes[BASELINE]["metrics"]["total"]["success"]
    after = outcomes[candidate]["metrics"]["total"]["success"]
    print(f"과거 근거 | {before}/100 → {after}/100 | {candidate}", flush=True)
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        raise SystemExit(product_worker(sys.argv[2], sys.argv[3:]))
    try:
        result = main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"검색 또는 모델 준비 실패 | 종료 코드 {exc.returncode}") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc)) from None
    print(f"과거 미회수 실험 완료 | {datetime.now(shared.KST):%Y-%m-%d %H:%M:%S KST} | {result}", flush=True)
