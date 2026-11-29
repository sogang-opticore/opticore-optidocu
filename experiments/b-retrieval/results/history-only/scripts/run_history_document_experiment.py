#!/usr/bin/env python3
"""OptiDocu job 1: document and complementary evidence slots for history-only questions."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import runpy
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import run_history_only_experiments as previous


shared = previous.shared
BASELINE = "rrf-1-1-1"
REFERENCE = "sparse-2"
POLICIES = {
    BASELINE: {"sparse_weight": 1, "document_slot": False, "companion_slot": False},
    REFERENCE: {"sparse_weight": 2, "document_slot": False, "companion_slot": False},
    "document-slot": {"sparse_weight": 2, "document_slot": True, "companion_slot": False},
    "companion-slot": {"sparse_weight": 2, "document_slot": False, "companion_slot": True},
    "document-and-companion": {"sparse_weight": 2, "document_slot": True, "companion_slot": True},
}


def doc_key(record):
    return record.get("case_id", ""), record["doc_id"], record["revision"], record["source"]


def hit_doc(hit):
    return doc_key(hit["members"][0])


class DocumentView:
    """Restrict the product chunk retriever to records already authorized for one document."""

    def __init__(self, index, rows):
        self.index = index
        self.rows = rows

    def _model(self):
        return self.index._model()

    def records(self, *args, **kwargs):
        return self.rows


def select_document(query, documents, excluded, named, bm25):
    candidates = [(key, rows) for key, rows in sorted(documents.items()) if not named or key[0] in named]
    if not candidates:
        return None
    metadata, bodies = [], []
    for key, rows in candidates:
        titles = [row.get("title", "").split(" / ", 1)[0] for row in rows]
        fields = [key[0], key[1], *titles, *(row.get("target", "") for row in rows),
                  *(code for row in rows for code in row.get("codes", ()))]
        metadata.append("\n".join(dict.fromkeys(field for field in fields if field)))
        bodies.append("\n".join(row["text"] for row in rows))
    scores = defaultdict(float)
    for texts in (metadata, bodies):
        values = bm25(query, texts)
        order = sorted((i for i, value in enumerate(values) if value > 0), key=values.__getitem__, reverse=True)
        for rank, index in enumerate(order, 1):
            scores[index] += 1 / (20 + rank)
    ranked = sorted(scores, key=lambda i: (-scores[i], candidates[i][0]))
    return next((candidates[i][0] for i in ranked if candidates[i][0] not in excluded), None)


def companion_hit(query_terms, selected, excluded, within_document, content_terms):
    terms_seen = defaultdict(set)
    for hit in selected:
        terms_seen[hit_doc(hit)].update(content_terms(hit["text"]))
    anchors = list(dict.fromkeys(hit_doc(hit) for hit in selected))[:2]
    best, best_key = None, (0, 0, 0, 0)
    for document_rank, key in enumerate(anchors):
        still_needed = query_terms - terms_seen[key]
        if not still_needed:
            continue
        for passage_rank, hit in enumerate(within_document(key), 1):
            if previous.identity(hit) in excluded:
                continue
            terms = content_terms(hit["text"])
            extra = len(still_needed & terms)
            score = (extra, len(query_terms & terms), -document_rank, -passage_rank)
            if extra and score > best_key:
                best, best_key = hit, score
    return best


def augment(default, options, policy, original, merge, bm25, terms):
    history = default["history"]
    limit = previous.PRIMARY_K
    if not history:
        return default, []
    index = options["index"]
    reading = options["reading"]
    company, division = options["company"], options["division"]
    records = index.records(company, division, as_of=reading.as_of, department=options["department"])
    documents = defaultdict(list)
    for row in records:
        documents[doc_key(row)].append(row)
    narrowed_settings = merge(options["settings"], {"history": {"case_focus": False}}, source="document experiment")

    def within_document(key):
        if key not in documents:
            return []
        subset = DocumentView(index, documents[key])
        return original(**{**options, "index": subset, "settings": narrowed_settings, "history_top_k": 8})["history"]

    selected = []
    if policy["document_slot"]:
        named = set(index.named_cases(company, division, options["query"], as_of=reading.as_of))
        # Use a different file from the original top six to test document recall.
        excluded = {hit_doc(hit) for hit in history[:limit]}
        key = select_document(options["query"], documents, excluded, named, bm25)
        if key is not None:
            ranked = within_document(key)
            if ranked:
                selected.append(("document", ranked[0]))
    if policy["companion_slot"]:
        additions = [hit for _, hit in selected]
        prefix = history[:limit - len(additions) - 1]
        existing = {previous.identity(hit) for hit in [*history[:limit], *additions]}
        extra = companion_hit(set(options["lexical"]), [*prefix, *additions], existing, within_document, terms)
        if extra is not None:
            selected.append(("companion", extra))
    if not selected:
        return default, []
    inserted = {previous.identity(hit) for _, hit in selected}
    keep = limit - len(selected)
    ranked = [*history[:keep], *(hit for _, hit in selected),
              *(hit for hit in history[keep:] if previous.identity(hit) not in inserted)]
    trace = [{"slot": kind, "path": hit_doc(hit)[-1], "locators": [m["locator"] for m in hit["members"]]}
             for kind, hit in selected]
    return {**default, "history": ranked}, trace


def worker(name, trace_file, args):
    tool = Path.cwd() / shared.TOOLS / "product_hits.py"
    spec = importlib.util.spec_from_file_location("history_document_product_hits", tool)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    policy = POLICIES[name]
    traces = []
    if policy["document_slot"] or policy["companion_slot"]:
        from optidocu.a_pipeline.retrieval import bm25_scores

        original = module.retrieve

        def retrieve(**options):
            default = original(**options)
            if options["scope"] != "history":
                return default
            result, inserted = augment(default, options, policy, original, module.merge, bm25_scores, module.content_terms)
            traces.append({"case": options["division"], "query": options["query"], "inserted": inserted})
            return result

        module.retrieve = retrieve
    result = module.main(args)
    shared.write_json(Path(trace_file), traces)
    return result


def run_search(repo, out, split, name, env, signature, ids):
    params = {"history": {**previous.HISTORY, "sparse_weight": POLICIES[name]["sparse_weight"]},
              "rfq": shared.RFQ, "both": shared.BOTH}
    path = out / "ranks" / f"{name}.jsonl"
    trace = out / "ranks" / f"{name}.slots.json"
    started = time.monotonic()
    subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", name, str(trace),
                    "--split", split, "--data-root", str(out / "input"), "--budget", "product", "--no-rfq-codes",
                    "--params", json.dumps(params), "--work", str(out / "cache"), "--output", str(path)],
                   cwd=repo, env=env, check=True)
    rows = shared.read_jsonl(path)
    meta = shared.read_json(path.with_suffix(".meta.json"))
    if (len(rows) != 50 or {row["id"] for row in rows} != ids or meta["questions"] != 50
            or meta["embedding"] != signature or meta["split"] != split or meta["budget"] != "product"
            or any(meta["settings"]["history"].get(k) != v for k, v in params["history"].items())):
        raise ValueError(f"{name}: 검색 결과의 문항·모델·설정이 계획과 다릅니다.")
    trace_rows = shared.read_json(trace)
    stats = {key: meta.get(key) for key in ("commit", "query_ms", "unreadable_files", "unmapped_chunks")}
    stats["wall_seconds"] = round(time.monotonic() - started, 2)
    stats["slot_questions"] = sum(bool(row["inserted"]) for row in trace_rows)
    return {row["id"]: row["hits"] for row in rows}, stats


def shortlist(rows):
    compared = {previous.BASELINE: rows[REFERENCE], **{n: r for n, r in rows.items() if n not in (BASELINE, REFERENCE)}}
    name, metrics = previous.shortlist(compared)
    metrics[REFERENCE] = metrics.pop(previous.BASELINE)
    metrics[BASELINE] = previous.compare(rows[REFERENCE], rows[BASELINE])
    return (REFERENCE if name == previous.BASELINE else name), metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("dev", "validation", "final"), default="dev")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--e5-dir", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if (args.phase != "dev") != (args.plan is not None):
        parser.error("validation이나 final에서 같은 실험의 --plan을 지정하세요.")
    repo = args.repo.expanduser().resolve()
    evaluate = runpy.run_path(str(repo / shared.TOOLS / "score.py"))["evaluate"]
    engine = hashlib.sha256(Path(__file__).read_bytes() + Path(previous.__file__).read_bytes()
                            + bytes.fromhex(shared.engine_signature(repo))).hexdigest()
    env = shared.model_environment(repo, args.e5_dir)
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
    signature = shared.embedding_signature(repo, env)
    names = list(POLICIES)
    frozen = None
    if args.phase != "dev":
        plan = shared.read_json(args.plan.expanduser())
        frozen = plan["candidate"]
        if (plan["engine"] != engine or plan["embedding"] != signature or frozen not in POLICIES
                or plan["candidate_policy"] != POLICIES[frozen]):
            raise ValueError("동결한 검색 정책·코드·모델이 현재 실행과 일치하지 않습니다.")
        names = list(dict.fromkeys((BASELINE, REFERENCE, frozen)))

    stamp = datetime.now(shared.KST).strftime("%Y%m%d-%H%M%S")
    location = args.out or Path("artifacts/b-retrieval") / f"exp1-history-documents-{args.phase}-{stamp}KST"
    out = (repo / location.expanduser()).resolve()
    out.mkdir(parents=True, exist_ok=False)
    print(f"결과 폴더 | {out}", flush=True)
    gold, ids = previous.stage_questions(repo, args.phase, out)
    start = time.monotonic()
    rows, stats = {}, {}
    for step, name in enumerate(names, 1):
        print(f"[{step}/{len(names)}] 시작 | {name}", flush=True)
        raw, stats[name] = run_search(repo, out, args.phase, name, env, signature, ids)
        rows[name] = previous.score(evaluate, gold, raw)
        complete = sum(row["complete"] for row in rows[name])
        eta = datetime.now(shared.KST) + timedelta(seconds=(time.monotonic() - start) / step * (len(names) - step))
        print(f"[{step}/{len(names)}] 과거 단독 {complete}/50 | 예상 종료 {eta:%H:%M:%S KST}", flush=True)

    selected, comparisons = shortlist(rows)
    if args.phase != "dev":
        selected = frozen
    reference = rows[REFERENCE]
    report = {"phase": args.phase, "engine": engine, "embedding": signature, "primary_top_k": previous.PRIMARY_K,
              "char_cap": shared.CHAR_CAP, "baseline": BASELINE, "reference": REFERENCE, "candidate": selected,
              "settings": {name: POLICIES[name] for name in names}, "versus_sparse2": comparisons,
              "versus_rrf111": {name: previous.compare(rows[BASELINE], group) for name, group in rows.items()},
              "run_stats": stats, "by_rfq": {
                  case: previous.compare(reference, [row for row in rows[selected] if row["case"] == case])
                  for case in sorted({row["case"] for row in reference})}}
    if args.phase == "dev":
        fold_inputs = {previous.BASELINE: reference, **{n: r for n, r in rows.items() if n not in (BASELINE, REFERENCE)}}
        report["grouped_dev_holdout"] = previous.grouped_check(fold_inputs)
        for fold in report["grouped_dev_holdout"]["folds"]:
            if fold["selected"] == previous.BASELINE:
                fold["selected"] = REFERENCE
        shared.write_json(out / "validation-plan.json", {"engine": engine, "embedding": signature, "candidate": selected,
                                                          "candidate_policy": POLICIES[selected]})
    elif any(row["case"] == "E07" for row in reference):
        report["excluding_E07"] = previous.compare(reference, [row for row in rows[selected] if row["case"] != "E07"])
    previous.write_curve(out / "k-curve.csv", rows)
    shared.write_json(out / "paired-diagnostics.json", rows)
    report["elapsed_seconds"] = round(time.monotonic() - start, 2)
    shared.write_json(out / f"{args.phase}-report.json", report)
    print(f"과거 단독 | {comparisons[REFERENCE]['complete']}/50 → {comparisons[selected]['complete']}/50 | {selected}", flush=True)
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
    print(f"과거 문서·근거 실험 완료 | {datetime.now(shared.KST):%Y-%m-%d %H:%M:%S KST} | {result}", flush=True)
