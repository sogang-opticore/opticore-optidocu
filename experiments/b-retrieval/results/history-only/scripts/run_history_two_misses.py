#!/usr/bin/env python3
"""Diagnose two previously missed OptiDocu history-only development questions."""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import runpy
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from datetime import date, datetime
from itertools import zip_longest
from pathlib import Path

import run_history_document_experiment as document


previous = document.previous
shared = document.shared
TARGETS = {"B-DEV-HISTORY-047", "B-DEV-HISTORY-048"}
POLICIES = {
    "sparse-2": ("baseline", False),
    "automatic-case": ("automatic", False),
    "automatic-case-split": ("automatic", True),
    "known-case": ("known-case", False),
    "known-document": ("known-document", False),
    "known-document-split": ("known-document", True),
}
DATASET = Path("datasets/automotive-rfq")
_MONTH = re.compile(r"(?<!\d)(?:(20\d{2})\s*년\s*)?(1[0-2]|[1-9])\s*월")
_DATE = re.compile(r"(?<!\d)20\d{2}-\d{2}-\d{2}(?!\d)")
_BOUNDARY = re.compile(r"(?<=[?!.。！？])\s+")


def issue_dates(fields):
    for key, value in fields.items():
        if "작성" in key or "발행" in key:
            for text in _DATE.findall(value):
                yield date.fromisoformat(text)


def revision(text, code):
    return {match.upper() for match in re.findall(
        rf"(?<![a-z0-9]){re.escape(code)}(?:\s+|/)([a-z])(?=$|[^a-z0-9])", text, flags=re.I)}


def automatic_case(query, records, parse_header, identifiers, root):
    months = {(int(y) if y else None, int(m)) for y, m in _MONTH.findall(query)}
    codes = [code for code in identifiers(query) if not code.startswith("req-") and "/" not in code]
    if len(months) != 1 or not codes:
        return None, []
    year, month = next(iter(months))
    requested_revisions = {code: revision(query, code) for code in codes}
    past = defaultdict(dict)
    for row in records:
        name, path = row.get("case_id"), row["source"]
        if name and path not in past[name] and Path(path).suffix.lower() in {".md", ".markdown"}:
            past[name][path] = row
    eligible = []
    for name, documents in sorted(past.items()):
        issue, matching = [], set()
        for path, row in documents.items():
            source = root / DATASET / path
            if not source.resolve().is_relative_to((root / DATASET).resolve()):
                raise ValueError(f"허용된 데이터셋 경로를 벗어났습니다. {path}")
            fields = parse_header(source.read_text(encoding="utf-8-sig").splitlines()).fields
            issue.extend(issue_dates(fields))
            target = " ".join([row.get("target", ""), *(v for k, v in fields.items() if "대상" in k)])
            target_codes = set(identifiers(target))
            for code in codes:
                if code in target_codes and (not requested_revisions[code] or requested_revisions[code] & revision(target, code)):
                    matching.add(code)
        first = min(issue) if issue else None
        if first and first.month == month and (year is None or first.year == year) and matching:
            eligible.append({"case": name, "earliest_issue": first.isoformat(), "matched_targets": sorted(matching)})
    if len(eligible) == 1:
        return eligible[0]["case"], eligible
    return None, eligible


def stage(repo, out):
    source = repo / shared.DATA / "dev"
    questions = [q for q in shared.read_jsonl(source / "questions.jsonl") if q["id"] in TARGETS]
    gold = [q for q in shared.read_jsonl(source / "gold.jsonl") if q["id"] in TARGETS]
    if (len(questions) != 2 or len(gold) != 2 or {q["id"] for q in questions} != TARGETS
            or {q["id"] for q in gold} != TARGETS or any(q["mode"] != "history" for q in (*questions, *gold))):
        raise ValueError("과거 이력 단독 047·048 문항의 검색 입력과 정답을 확인하세요.")
    staged = out / "input" / "dev"
    staged.mkdir(parents=True)
    shutil.copyfile(source / "corpus.json", staged / "corpus.json")
    (staged / "questions.jsonl").write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in questions),
                                          encoding="utf-8")
    oracle = {}
    for q in gold:
        paths = sorted({e["path"] for e in q["evidence"].values() if e["source"] == "history"})
        cases = {Path(path).parts[1] for path in paths if path.startswith("histories/")}
        if len(cases) != 1 or q["case"] in oracle:
            raise ValueError("각 진단 문항에서 정답 과거 사례 하나와 별도 입력 사례를 확인하세요.")
        oracle[q["case"]] = {"case": cases.pop(), "paths": paths}
    shared.write_json(out / "known-evidence-diagnostic.json", oracle)
    return gold, questions


def worker(name, trace_path, oracle_path, args):
    root = Path.cwd()
    tool = root / shared.TOOLS / "product_hits.py"
    spec = importlib.util.spec_from_file_location("history_two_misses_product_hits", tool)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    mode, split_query = POLICIES[name]
    traces = {}
    if mode != "baseline":
        from optidocu.a_pipeline.retrieval import identifiers
        from optidocu.ingestion.header import parse_header

        known = shared.read_json(Path(oracle_path)) if mode.startswith("known-") else {}
        original = module.retrieve

        def retrieve(**options):
            index = options["index"]
            division = options["division"]
            moment = options["reading"].as_of
            query = options["query"]
            eligible = index.records(options["company"], division, as_of=moment, department=options["department"])
            if mode == "automatic":
                target, possible = automatic_case(query, eligible, parse_header, identifiers, root)
                paths = None
            else:
                target = known[division]["case"]
                possible = []
                paths = set(known[division]["paths"]) if mode == "known-document" else None
            records = [r for r in eligible if r.get("case_id") == target and (paths is None or r["source"] in paths)]
            trace = {"selected_case": target, "automatic_candidates": possible,
                     "document_count": len({r["source"] for r in records}), "subqueries": []}
            traces[division] = trace
            if target is None:
                return original(**options)
            if not records:
                raise ValueError(f"{division}: 선택한 과거 사례·문서가 허용 검색 범위에 없습니다.")
            settings = module.merge(options["settings"], {"history": {"case_focus": False}}, source="targeted diagnosis")
            scoped = {**options, "settings": settings, "index": document.DocumentView(index, records)}
            result = original(**scoped)
            parts = [part.strip() for part in _BOUNDARY.split(query) if part.strip()]
            if not split_query or not 2 <= len(parts) <= 3:
                return result
            trace["subqueries"] = parts
            when = datetime.fromisoformat(moment)
            rankings = []
            for part in parts:
                reading = module.interpret(part, now=when, as_of=when, scope="history")
                lexical = module.content_terms(reading.question) | set(reading.codes)
                rankings.append(original(**{**scoped, "query": reading.question, "reading": reading,
                                             "lexical": lexical})["history"])
            seen, combined = set(), []
            for pair in zip_longest(*rankings, fillvalue=None):
                for hit in pair:
                    if hit is not None and previous.identity(hit) not in seen:
                        combined.append(hit)
                        seen.add(previous.identity(hit))
            combined.extend(hit for hit in result["history"] if previous.identity(hit) not in seen)
            return {**result, "history": combined}

        module.retrieve = retrieve
    status = module.main(args)
    shared.write_json(Path(trace_path), traces)
    return status


def run(repo, out, name, env, model):
    path = out / "ranks" / f"{name}.jsonl"
    trace = out / "ranks" / f"{name}.routing.json"
    params = {"history": {**previous.HISTORY, "sparse_weight": 2}, "rfq": shared.RFQ, "both": shared.BOTH}
    subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", name, str(trace),
                    str(out / "known-evidence-diagnostic.json"), "--split", "dev", "--data-root", str(out / "input"),
                    "--budget", "product", "--no-rfq-codes", "--params", json.dumps(params),
                    "--work", str(out / "cache"), "--output", str(path)], cwd=repo, env=env, check=True)
    rows = shared.read_jsonl(path)
    meta = shared.read_json(path.with_suffix(".meta.json"))
    if (len(rows) != 2 or {row["id"] for row in rows} != TARGETS or meta["embedding"] != model
            or meta["questions"] != 2 or meta["budget"] != "product" or meta["split"] != "dev"
            or any(meta["settings"]["history"].get(k) != v for k, v in params["history"].items())):
        raise ValueError(f"{name}: 검색 결과의 문항·모델·설정이 계획과 다릅니다.")
    return {row["id"]: row["hits"] for row in rows}, shared.read_json(trace)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--e5-dir", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    repo = args.repo.expanduser().resolve()
    evaluate = runpy.run_path(str(repo / shared.TOOLS / "score.py"))["evaluate"]
    env = shared.model_environment(repo, args.e5_dir)
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
    model = shared.embedding_signature(repo, env)
    stamp = datetime.now(shared.KST).strftime("%Y%m%d-%H%M%S")
    location = args.out or Path("artifacts/b-retrieval") / f"exp1-history-two-misses-dev-{stamp}KST"
    out = (repo / location.expanduser()).resolve()
    out.mkdir(parents=True, exist_ok=False)
    print(f"결과 폴더 | {out}", flush=True)
    labels, questions = stage(repo, out)
    qids = {q["case"]: q["id"] for q in questions}
    started = time.monotonic()
    reports = {}
    for step, name in enumerate(POLICIES, 1):
        print(f"[{step}/{len(POLICIES)}] 시작 | {name}", flush=True)
        raw, routing = run(repo, out, name, env, model)
        rows = previous.score(evaluate, labels, raw)
        label_by_id = {q["id"]: q for q in labels}
        for row in rows:
            q = label_by_id[row["id"]]
            chosen, _ = shared.take_spans(raw[row["id"]], previous.PRIMARY_K, shared.CHAR_CAP)
            scored = evaluate(q, chosen, match="reviewed")
            row["top6_required_facts"] = {fact["id"]: fact["found"] for fact in scored["facts"]}
            row["top6_paths"] = sorted({hit["path"] for hit in chosen})
        complete = sum(row["complete"] for row in rows)
        reports[name] = {"complete": complete, "items": rows, "routing": {qids[key]: value for key, value in routing.items()}}
        print(f"[{step}/{len(POLICIES)}] {name} | 과거 근거 {complete}/2", flush=True)
    shared.write_json(out / "targeted-report.json", {
        "assessment": "two previously missed development questions; descriptive diagnosis only",
        "embedding": model, "top_k": previous.PRIMARY_K, "char_cap": shared.CHAR_CAP,
        "results": reports, "elapsed_seconds": round(time.monotonic() - started, 2),
    })
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        raise SystemExit(worker(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5:]))
    try:
        result = main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"검색 또는 모델 준비 실패 | 종료 코드 {exc.returncode}") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc)) from None
    print(f"두 문항 집중 실험 완료 | {datetime.now(shared.KST):%Y-%m-%d %H:%M:%S KST} | {result}", flush=True)
