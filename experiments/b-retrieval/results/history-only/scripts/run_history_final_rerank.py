#!/usr/bin/env python3
"""Final OptiDocu history-only experiment: rerank one shared sparse-2 candidate list."""

from __future__ import annotations

import argparse
import hashlib
import re
import runpy
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from functools import lru_cache
from itertools import combinations
from math import log1p
from pathlib import Path

import run_history_only_experiments as previous


shared = previous.shared
BASELINE = "sparse-2"
POLICIES = {
    "residual-keep4": (4, False),
    "facets-keep4": (4, True),
    "facets-keep3": (3, True),
}
DATASET = Path("datasets/automotive-rfq")
_ABBREVIATION = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2,6})(?![A-Za-z0-9-])")
_CLAUSE_BREAK = re.compile(r"(?<=[?!.。！？])\s+|\s+(?:그리고|또한|및)\s+|(?<=[가-힣])[와과]\s+(?=[A-Z]{2,6}\s)")


def keywords(text, content_terms):
    return set(content_terms(text)) | {token.casefold() for token in _ABBREVIATION.findall(text)}


def question_facets(question, content_terms):
    parts = [keywords(part, content_terms) for part in _CLAUSE_BREAK.split(question) if part.strip()]
    if len(parts) < 2:
        return []
    common = set.intersection(*parts)
    return [terms - common for terms in parts if terms - common]


def chunks_of(hits):
    chunks = {}
    for span in hits:
        chunks.setdefault(span["chunk"], []).append(span)
    return list(chunks.values())


def flatten(chunks):
    return [{**span, "chunk": rank} for rank, chunk in enumerate(chunks, 1) for span in chunk]


def length(spans):
    return sum(span["end"] - span["start"] for span in spans)


def terms_of(spans, source_text, content_terms):
    return set().union(*(keywords(source_text(span["path"], span["sha256"])[span["start"]:span["end"]], content_terms)
                         for span in spans))


def coverage(sets, weights, facets):
    covered = set().union(*sets)
    total = sum(weights[t] for t in weights if t in covered) / sum(weights.values())
    if not facets:
        return total
    # Treat a question facet as supported when one chunk matches its own terms.
    supported = [max(sum(weights[t] for t in facet if t in chunk) / sum(weights[t] for t in facet)
                     for chunk in sets) for facet in facets]
    return total + sum(supported) / len(supported)


def rerank(question, hits, policy, source_text, content_terms):
    keep, use_facets = policy
    chunks = chunks_of(hits)
    k = min(previous.PRIMARY_K, len(chunks))
    trace = {"changed": False, "preserved_prefix": keep, "promoted": [], "facets": 0}
    if k <= keep or any(len(chunk) == 0 for chunk in chunks):
        return hits, trace

    query = keywords(question, content_terms)
    if not query:
        return hits, trace
    sets = [terms_of(chunk, source_text, content_terms) & query for chunk in chunks]
    counts = Counter(t for terms in sets for t in terms)
    weights = {t: log1p((1 + len(sets)) / (1 + counts[t])) for t in sorted(query) if counts[t] > 0}
    if not weights:
        return hits, trace
    facets = [sorted(part & weights.keys()) for part in question_facets(question, content_terms)] if use_facets else []
    facets = [part for part in facets if part]
    if len(facets) < 2:
        facets = []
    trace["facets"] = len(facets)

    sizes = [length(chunk) for chunk in chunks]
    base_spans, base_chars = shared.take_spans(hits, k, shared.CHAR_CAP)
    # The baseline can end halfway through a chunk. Score only the text it actually delivered.
    delivered = [terms_of(chunk, source_text, content_terms) & query for chunk in chunks_of(base_spans)]
    base_score = coverage(delivered, weights, facets)
    prefix_size = sum(sizes[:keep])
    best = None
    best_score = (round(base_score, 12), -sum(range(keep, k)), -base_chars)
    for indexes in combinations(range(keep, len(chunks)), k - keep):
        used = prefix_size + sum(sizes[i] for i in indexes)
        if used > shared.CHAR_CAP:
            continue
        score = coverage([*sets[:keep], *(sets[i] for i in indexes)], weights, facets)
        priority = (round(score, 12), -sum(indexes), -used)
        if priority > best_score:
            best, best_score = indexes, priority
    if best is None or best == tuple(range(keep, k)):
        return hits, trace
    selected = {*range(keep), *best}
    order = [*range(keep), *best, *(i for i in range(keep, len(chunks)) if i not in selected)]
    trace.update(changed=True, promoted=[{"original_rank": i + 1, "path": chunks[i][0]["path"],
                                          "spans": [[s["start"], s["end"]] for s in chunks[i]]}
                                         for i in best if i >= k],
                 dropped_from_top6=[i + 1 for i in range(keep, k) if i not in selected],
                 baseline_characters=base_chars, selected_characters=-best_score[2])
    return flatten([chunks[i] for i in order]), trace


def best_alternative(rows, traces):
    base = rows[BASELINE]
    scores = {name: previous.compare(base, result) for name, result in rows.items()}
    options = [name for name, by_id in traces.items() if any(row["changed"] for row in by_id.values())]

    def priority(name):
        m = scores[name]
        return (not m["lost"], m["complete"], -len(m["lost"]), -m["mean_characters"])

    return max(options, key=priority) if options else BASELINE, scores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("dev", "validation", "final"), default="dev")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--e5-dir", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if (args.phase != "dev") != (args.plan is not None):
        parser.error("validation 또는 final에는 같은 실험의 --plan을 지정하세요.")
    repo = args.repo.expanduser().resolve()
    sys.path.insert(0, str(repo / "src"))
    from optidocu.b_pipeline.interpret import content_terms

    evaluate = runpy.run_path(str(repo / shared.TOOLS / "score.py"))["evaluate"]
    digest = hashlib.sha256(Path(__file__).read_bytes() + Path(previous.__file__).read_bytes()
                            + bytes.fromhex(shared.engine_signature(repo))).hexdigest()
    env = shared.model_environment(repo, args.e5_dir)
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
    signature = shared.embedding_signature(repo, env)
    setting = {"history": {**previous.HISTORY, "sparse_weight": 2}, "outside_slots": 0}
    names, frozen = list(POLICIES), None
    if args.phase != "dev":
        plan = shared.read_json(args.plan.expanduser())
        frozen = plan["candidate"]
        if (plan["engine"] != digest or plan["embedding"] != signature or plan["ranker"] != setting
                or (frozen != BASELINE and frozen not in POLICIES)):
            raise ValueError("동결한 모델·코드·파라미터와 현재 환경이 일치하지 않습니다.")
        names = [] if frozen == BASELINE else [frozen]

    stamp = datetime.now(shared.KST).strftime("%Y%m%d-%H%M%S")
    location = args.out or Path("artifacts/b-retrieval") / f"exp1-history-final-rerank-{args.phase}-{stamp}KST"
    out = (repo / location.expanduser()).resolve()
    out.mkdir(parents=True, exist_ok=False)
    print(f"결과 폴더 | {out}", flush=True)
    gold, ids = previous.stage_questions(repo, args.phase, out)
    questions = shared.read_jsonl(out / "input" / args.phase / "questions.jsonl")
    root = (repo / DATASET).resolve()

    @lru_cache(maxsize=None)
    def source_text(path, expected):
        file = (root / path).resolve()
        if not file.is_relative_to(root):
            raise ValueError(f"데이터셋 밖 원문 경로입니다. {path}")
        raw = file.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"검색 결과의 원문 SHA-256이 일치하지 않습니다. {path}")
        return raw.decode("utf-8")

    start = time.monotonic()
    print("[검색] 과거 단독 50문항의 sparse-2 상위 후보 16개 저장", flush=True)
    raw, stats = previous.retrieve(repo, out, args.phase, BASELINE, setting, env, signature, ids)
    rows = {BASELINE: previous.score(evaluate, gold, raw)}
    traces = {}
    for i, name in enumerate(names, 1):
        print(f"[{i}/{len(names)}] 저장된 순위 재배치 | {name}", flush=True)
        revised, traces[name] = {}, {}
        for q in questions:
            item_id = q["id"]
            revised[item_id], traces[name][item_id] = rerank(q["question"], raw[item_id], POLICIES[name], source_text, content_terms)
        rows[name] = previous.score(evaluate, gold, revised)
        print(f"[{i}/{len(names)}] 과거 단독 {sum(row['complete'] for row in rows[name])}/50", flush=True)

    selected, scores = best_alternative(rows, traces)
    if args.phase != "dev":
        selected = frozen
    primary = scores[selected]
    baseline = scores[BASELINE]
    report = {"phase": args.phase, "engine": digest, "embedding": signature, "top_k": previous.PRIMARY_K,
              "char_cap": shared.CHAR_CAP, "baseline": BASELINE, "candidate": selected, "results": scores,
              "ranker": setting, "ranker_stats": stats,
              "policies": {name: {"protected_ranks": POLICIES[name][0], "use_facets": POLICIES[name][1],
                                  "changed_questions": sum(r["changed"] for r in traces[name].values())} for name in names},
              "by_rfq": {case: {"baseline_complete": sum(r["complete"] for r in rows[BASELINE] if r["case"] == case),
                                **previous.compare(rows[BASELINE], [r for r in rows[selected] if r["case"] == case])}
                         for case in sorted({r["case"] for r in rows[BASELINE]})}}
    if args.phase == "dev":
        shared.write_json(out / "validation-plan.json", {"engine": digest, "embedding": signature, "ranker": setting,
                                                          "candidate": selected})
    elif any(row["case"] == "E07" for row in rows[BASELINE]):
        baseline_without = [r for r in rows[BASELINE] if r["case"] != "E07"]
        candidate_without = [r for r in rows[selected] if r["case"] != "E07"]
        report["excluding_E07"] = {"baseline_complete": sum(r["complete"] for r in baseline_without),
                                   **previous.compare(baseline_without, candidate_without)}
    shared.write_json(out / "paired-diagnostics.json", rows)
    shared.write_json(out / "selection-traces.json", traces)
    previous.write_curve(out / "k-curve.csv", rows)
    report["elapsed_seconds"] = round(time.monotonic() - start, 2)
    shared.write_json(out / f"{args.phase}-report.json", report)
    print(f"과거 단독 | {baseline['complete']}/50 → {primary['complete']}/50"
          f" | 회복 {len(primary['recovered'])} | 손실 {len(primary['lost'])} | {selected}", flush=True)
    return out


if __name__ == "__main__":
    try:
        result = main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"검색 또는 모델 준비 실패 | 종료 코드 {exc.returncode}") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc)) from None
    print(f"최종 과거 근거 실험 완료 | {datetime.now(shared.KST):%Y-%m-%d %H:%M:%S KST} | {result}", flush=True)
