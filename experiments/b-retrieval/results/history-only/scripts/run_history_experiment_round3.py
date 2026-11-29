#!/usr/bin/env python3
"""Task 5 / experiment 1, round 3: mixed evidence retrieval under 2,400 characters."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import runpy
import subprocess
import sys
import time
from collections import Counter, defaultdict, deque
from datetime import datetime, timedelta, timezone
from itertools import product, zip_longest
from pathlib import Path
from statistics import mean


TOOLS = Path("experiments/b-retrieval/tools")
DATA = Path("datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
CONFIG = Path("configs/b-pipeline/retrieval.json")
KST = timezone(timedelta(hours=9), "KST")
SOURCES = ("history", "current")
CHAR_LIMIT = 2400
ALLOCATIONS = ((3, 3), (2, 4), (4, 2), (3, 4), (4, 3), (3, 6), (4, 6), (3, 12))
RANK_BASELINE = "h400-o80-r60__q400-o80-r60"
RANK_ROUND2 = "h400-o0-r20__q400-o80-r60"
BASELINE = (RANK_BASELINE, 3, 3, "history", False)
ROUND2 = (RANK_ROUND2, 3, 3, "history", False)

# Reuse the repository's loader, retrieval, and coordinate mapping. Save the
# ranked queues before its cross-source duplicate/refill policy changes them.
# The native output stays intact for comparison with round 2 (depth 16+3).
CAPTURE_QUEUES = '''
import sys
from pathlib import Path

path = Path(sys.argv[1]).resolve()
sys.argv = sys.argv[1:]
source = path.read_text(encoding="utf-8-sig")
queue_marker = '        want = {"history": budget[scope][0], "current": budget[scope][1]}'
row_marker = '        out.append({"id": question["id"], "hits": hits})'
if source.count(queue_marker) != 1 or source.count(row_marker) != 1:
    raise SystemExit("product_hits.py가 바뀌었습니다. 2차 실험의 worktree에서 실행하세요.")
source = source.replace(queue_marker, '        ranked_queues = {name: list(queue) for name, queue in queues.items()}\\n' + queue_marker)
source = source.replace(row_marker, '        out.append({"id": question["id"], "hits": hits, "queues": ranked_queues})')
exec(compile(source, str(path), "exec"), {"__name__": "__main__", "__file__": str(path)})
'''


def retriever(size, overlap, rrf, *, table_atomic=False):
    return {
        "chunk_size": size, "chunk_overlap": overlap, "rrf_k": rrf,
        "dense_weight": 1.0, "sparse_weight": 1.0, "code_weight": 1.0,
        "per_document": 0, "table_atomic": table_atomic, "table_max_chars": 2400,
    }


def rank_settings():
    grid = {}

    def add(h_overlap, h_rrf, q_size, q_overlap, q_rrf, *, table=False):
        name = f"h400-o{h_overlap}-r{h_rrf}__q{q_size}-o{q_overlap}-r{q_rrf}"
        if table:
            name += "-atomic"
        grid[name] = {
            "history": {**retriever(400, h_overlap, h_rrf), "top_k": 16, "case_focus": True},
            "rfq": {**retriever(q_size, q_overlap, q_rrf, table_atomic=table),
                    "top_k": 6, "header_chunks": 50},
            "both": {"history_top_k": 16, "rfq_top_k": 3},
        }

    for overlap, rrf in product((80, 0, 20, 40), (60, 20)):
        add(overlap, rrf, 400, 80, 60)
    for size, overlap, rrf in ((400, 80, 20), (300, 60, 60), (200, 40, 60), (200, 40, 20)):
        add(80, 60, size, overlap, rrf)
    add(80, 60, 400, 80, 60, table=True)
    add(0, 20, 200, 40, 20)
    add(40, 20, 200, 40, 20)
    return grid


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def engine_signature(repo):
    files = sorted((repo / "src/optidocu").rglob("*.py"))
    files += [repo / CONFIG, repo / TOOLS / "product_hits.py", repo / TOOLS / "score.py",
              repo / "pyproject.toml", repo / "requirements-a-search.txt"]
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for path in files:
        digest.update(path.relative_to(repo).as_posix().encode() + b"\0")
        digest.update(bytes.fromhex(sha256(path)))
    return digest.hexdigest()


def setup_model(repo, e5_dir):
    model = e5_dir or Path(os.environ.get("OPTIDOCU_E5_DIR") or "artifacts/models/multilingual-e5-small")
    model = (repo / model.expanduser()).resolve()
    for name in ("model_quantized.onnx", "tokenizer.json"):
        if not (model / name).is_file():
            raise ValueError(f"E5 파일 없음. --e5-dir을 확인하세요. {model / name}")
    env = {key: value for key, value in os.environ.items() if not key.startswith("OPTIDOCU_QA_")}
    env.update(OPTIDOCU_QA_RETRIEVAL_CONFIG=str(repo / CONFIG), OPTIDOCU_E5_DIR=str(model),
               PYTHONIOENCODING="utf-8")
    check = (
        "import sys; sys.path.insert(0, 'src'); "
        "from optidocu.a_pipeline.retrieval import local_embedder; "
        "m = local_embedder(); "
        "assert len(m.encode(['포장 요구'], query=True)[0]) == 384; print(m.signature)"
    )
    result = subprocess.run([sys.executable, "-c", check], cwd=repo, env=env, check=True,
                            stdout=subprocess.PIPE, encoding="utf-8")
    signature = result.stdout.strip().splitlines()[-1]
    print(f"E5 OK (384) | {signature}", flush=True)
    return env, signature


def load_labels(repo, split):
    directory = repo / DATA / split
    questions = read_jsonl(directory / "questions.jsonl")
    gold = read_jsonl(directory / "gold.jsonl")
    ids = {q["id"]: (q["case"], q["mode"]) for q in questions}
    if (len(questions) != 150 or len(ids) != 150 or len(gold) != 150
            or ids != {q["id"]: (q["case"], q["mode"]) for q in gold}
            or Counter(q["mode"] for q in gold) != {"history": 50, "current": 50, "mixed": 50}):
        raise ValueError("문항과 정답의 ID·RFQ·유형이 일치하는지 확인하세요.")
    mixed = [q for q in gold if q["mode"] == "mixed"]
    for q in mixed:
        fact_sources = [
            {q["evidence"][ref]["source"] for option in fact["any_of"] for ref in option["all_of"]}
            for fact in q["required_evidence"]["all_of"]
        ]
        if any(len(sources) != 1 for sources in fact_sources) or set().union(*fact_sources) != set(SOURCES):
            raise ValueError(f"{q['id']}: 과거와 현재 필수 사실의 출처를 확인하세요.")
    return ids, mixed, {name: sha256(directory / name) for name in ("questions.jsonl", "gold.jsonl", "corpus.json")}


def run_search(repo, out, split, name, params, env, signature, ids):
    destination = out / "ranks" / f"{name}.jsonl"
    started = time.monotonic()
    subprocess.run(
        [sys.executable, "-c", CAPTURE_QUEUES, str(repo / TOOLS / "product_hits.py"),
         "--split", split, "--budget", "product", "--no-rfq-codes", "--params", json.dumps(params),
         "--work", str(out / "cache"), "--output", str(destination)],
        cwd=repo, env=env, check=True,
    )
    meta = read_json(destination.with_suffix(".meta.json"))
    if (meta["embedding"] != signature or meta["split"] != split or meta["questions"] != len(ids)
            or meta["budget"] != "product" or meta["rfq_codes_in_mixed"] is not False
            or any(meta["settings"][group][key] != value for group, values in params.items()
                   for key, value in values.items())):
        raise ValueError(f"{name}: 검색기 설정·데이터·모델이 실행 계획과 일치하지 않습니다.")
    rows = read_jsonl(destination)
    if len(rows) != len(ids) or {row["id"] for row in rows} != set(ids):
        raise ValueError(f"{name}: 검색 결과 문항이 정답과 일치하지 않습니다.")
    metric = {key: meta.get(key) for key in ("commit", "query_ms", "unreadable_files", "unmapped_chunks")}
    metric["wall_seconds"] = round(time.monotonic() - started, 2)
    return {row["id"]: row for row in rows if ids[row["id"]][1] == "mixed"}, metric


def select_chunks(queues, history_k, current_k):
    """Reapply product_hits' exact-span dedup and refill at the requested K."""
    remaining = {source: deque(queues[source]) for source in SOURCES}
    selected = {source: [] for source in SOURCES}
    limits = dict(zip(SOURCES, (history_k, current_k)))
    seen = set()
    for _ in range(max(limits.values())):
        for source in SOURCES:
            while len(selected[source]) < limits[source] and remaining[source]:
                chunk = [span for span in remaining[source].popleft()
                         if (span["path"], span["start"], span["end"]) not in seen]
                if chunk:
                    selected[source].append(chunk)
                    seen.update((span["path"], span["start"], span["end"]) for span in chunk)
                    break
    return selected


def uncovered(start, end, prior):
    """Subtract spans already delivered from this source and document version."""
    cursor = start
    for left, right in sorted(prior):
        if right <= cursor:
            continue
        if left >= end:
            break
        if left > cursor:
            yield cursor, left
        cursor = max(cursor, right)
        if cursor >= end:
            return
    if cursor < end:
        yield cursor, end


def pack(chunks, first, dedup, limit):
    second = "current" if first == "history" else "history"
    selected, delivered = [], defaultdict(list)
    characters = 0
    for pair in zip_longest(chunks[first], chunks[second], fillvalue=()):
        for chunk in pair:
            for span in chunk:
                key = (span["source"], span["path"], span["sha256"])
                start, end = span["start"], span["end"]
                if start == end:
                    continue
                intervals = uncovered(start, end, delivered[key]) if dedup else ((start, end),)
                for left, right in intervals:
                    if limit is not None:
                        right = min(right, left + limit - characters)
                    selected.append({**span, "start": left, "end": right})
                    characters += right - left
                    if limit is not None and characters == limit:
                        return selected, characters
                if dedup:
                    delivered[key].append((start, end))
    return selected, characters


def source_success(evaluate, question, spans):
    results = []
    for source in SOURCES:
        provided = [span for span in spans if span["source"] == source]
        facts = evaluate(question, provided, match="reviewed")["facts"]
        results.append(all(fact["found"] for fact in facts if source in fact["sources"]))
    return tuple(results)


def score_policy(evaluate, questions, chunks, first, dedup):
    rows = []
    for q in questions:
        spans, chars = pack(chunks[q["id"]], first, dedup, CHAR_LIMIT)
        history, current = source_success(evaluate, q, spans)
        rows.append({"id": q["id"], "case": q["case"], "history": history, "current": current,
                     "both": history and current, "characters": chars})
    return rows


def metrics(rows):
    by_case = defaultdict(list)
    for row in rows:
        by_case[row["case"]].append(row["both"])
    rates = [mean(success) for success in by_case.values()]
    history, current, both = (sum(row[key] for row in rows) for key in ("history", "current", "both"))
    return {"n": len(rows), "history": history, "current": current, "both": both,
            "history_only": history - both, "current_only": current - both,
            "neither": len(rows) - history - current + both, "rfq_macro_both": mean(rates),
            "worst_rfq_both": min(rates), "mean_characters": round(mean(row["characters"] for row in rows), 2)}


def changes(baseline, candidate):
    previous = {row["id"]: row for row in baseline}
    return {
        key: {
            "recovered": sorted(row["id"] for row in candidate if row[key] and not previous[row["id"]][key]),
            "lost": sorted(row["id"] for row in candidate if not row[key] and previous[row["id"]][key]),
        }
        for key in ("history", "current", "both")
    }


def policy_json(policy):
    name, history_k, current_k, first, dedup = policy
    return {"rank_setting": name, "history_top_k": history_k, "current_top_k": current_k,
            "first_in_context": first, "dedup_overlapping_spans": dedup}


def compare_options(rows_by_policy, excluded=frozenset()):
    subset = {policy: [row for row in rows if row["case"] not in excluded]
              for policy, rows in rows_by_policy.items()}
    scores = {policy: metrics(rows) for policy, rows in subset.items()}
    baseline = scores[BASELINE]
    initially_right = {row["id"] for row in subset[BASELINE] if row["both"]}

    def priority(policy):
        result = scores[policy]
        lost = sum(row["id"] in initially_right and not row["both"] for row in subset[policy])
        return (result["both"], result["rfq_macro_both"], -lost, result["worst_rfq_both"],
                -result["mean_characters"], -(policy[1] + policy[2]))

    ranked = sorted(subset, key=priority, reverse=True)
    eligible = [policy for policy in ranked if scores[policy]["both"] > baseline["both"]
                and scores[policy]["history"] >= baseline["history"]
                and scores[policy]["current"] >= baseline["current"]]
    return eligible[0] if eligible else BASELINE, ranked, scores, set(eligible)


def grouped_holdout(rows_by_policy):
    cases = {row["case"] for row in rows_by_policy[BASELINE]}
    related = {"D07", "D08"} & cases
    folds = [{case} for case in sorted(cases - related)] + ([related] if related else [])
    baseline_rows, held_rows, fold_report = [], [], []
    for held in folds:
        selected, _, _, _ = compare_options(rows_by_policy, held)
        reference = [row for row in rows_by_policy[BASELINE] if row["case"] in held]
        chosen = [row for row in rows_by_policy[selected] if row["case"] in held]
        baseline_rows.extend(reference)
        held_rows.extend(chosen)
        fold_report.append({"held_rfqs": sorted(held), "selected_on_other_rfqs": policy_json(selected),
                            "baseline": metrics(reference), "selected": metrics(chosen)})
    return {"baseline": metrics(baseline_rows), "selected": metrics(held_rows),
            "changes": changes(baseline_rows, held_rows), "folds": fold_report}


def diagnose(evaluate, questions, raw, policy, scored):
    _, history_k, current_k, first, dedup = policy
    result = []
    for q, row in zip(questions, scored, strict=True):
        queues = raw[q["id"]]["queues"]
        chunks = select_chunks(queues, history_k, current_k)
        uncut = source_success(evaluate, q, pack(chunks, first, dedup, None)[0])
        wide = source_success(evaluate, q, [span for source in SOURCES for chunk in queues[source]
                                              for span in chunk if span["start"] < span["end"]])
        failure = {}
        for source, in_selected, in_wide in zip(SOURCES, uncut, wide):
            if not row[source]:
                failure[source] = ("character_cap" if in_selected else
                                   "rank_or_duplicate_refill" if in_wide else "missing_from_saved_ranks")
        result.append({**row, "miss_stage": failure})
    return result


def round2_reference(evaluate, questions, raw):
    # Round 2 truncated the exported 16+3 stream to 3+3 and then clipped.
    chunks = {}
    for q in questions:
        grouped = {source: {} for source in SOURCES}
        for span in raw[q["id"]]["hits"]:
            grouped[span["source"]].setdefault(span["chunk"], []).append(span)
        chunks[q["id"]] = {source: list(groups.values())[:3] for source, groups in grouped.items()}
    return metrics(score_policy(evaluate, questions, chunks, "history", False))


def overlap_ablation(scores, raw_by_setting):
    def history_spans(rows):
        return {
            item_id: [
                [(span["path"], span["sha256"], span["start"], span["end"]) for span in chunk]
                for chunk in select_chunks(row["queues"], 3, 3)["history"]
            ]
            for item_id, row in rows.items()
        }

    results = []
    for rrf in (20, 60):
        suffix = "__q400-o80-r60"
        control = history_spans(raw_by_setting[f"h400-o80-r{rrf}{suffix}"])
        for overlap in (0, 20, 40, 80):
            name = f"h400-o{overlap}-r{rrf}{suffix}"
            spans = history_spans(raw_by_setting[name])
            results.append({
                "overlap": overlap, "rrf_k": rrf,
                "questions_with_changed_history_top3": sum(spans[q] != control[q] for q in spans),
                **scores[(name, 3, 3, "history", False)],
            })
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("dev", "validation"), default="dev")
    parser.add_argument("--plan", type=Path, help="3차 dev에서 작성한 validation-plan.json")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--e5-dir", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if (args.phase == "validation") != (args.plan is not None):
        parser.error("validation 단계에서만 --plan으로 3차 dev 계획을 지정하세요.")

    started = time.monotonic()
    repo = args.repo.expanduser().resolve()
    grid = rank_settings()
    budgets = list(product(ALLOCATIONS, SOURCES, (False, True)))
    ids, questions, data_signature = load_labels(repo, args.phase)
    evaluate = runpy.run_path(str(repo / TOOLS / "score.py"))["evaluate"]
    engine = engine_signature(repo)
    env, embedding = setup_model(repo, args.e5_dir)
    stamp = datetime.now(KST).strftime("%Y%m%d-%H%M%S")
    destination = args.out or Path("artifacts/b-retrieval") / f"exp1-round3-{args.phase}-{stamp}KST"
    out = (repo / destination.expanduser()).resolve()

    if args.phase == "dev":
        policies = [(name, *ks, first, dedup) for name in grid for ks, first, dedup in budgets]
        candidate = None
    else:
        plan = read_json(args.plan.expanduser())
        frozen = plan["candidate"]
        candidate = (frozen["rank_setting"], frozen["history_top_k"], frozen["current_top_k"],
                     frozen["first_in_context"], frozen["dedup_overlapping_spans"])
        if (plan["engine"] != engine or plan["embedding"] != embedding or plan["char_limit"] != CHAR_LIMIT
                or plan["baseline"] != policy_json(BASELINE) or candidate[0] not in grid
                or grid[candidate[0]] != plan["candidate_retrieval"]
                or ((candidate[1], candidate[2]), candidate[3], candidate[4]) not in budgets):
            raise ValueError("3차 dev 동결 계획이 코드·모델·설정과 일치하지 않습니다.")
        policies = list(dict.fromkeys((BASELINE, ROUND2, candidate)))

    out.mkdir(parents=True, exist_ok=False)
    print(f"결과 폴더 | {out}", flush=True)
    settings = list(dict.fromkeys(policy[0] for policy in policies))
    rows_by_policy, raw_by_setting, stats = {}, {}, {}
    for step, name in enumerate(settings, 1):
        print(f"[{step}/{len(settings)}] 검색 시작 | {name}", flush=True)
        raw, stats[name] = run_search(repo, out, args.phase, name, grid[name], env, embedding, ids)
        raw_by_setting[name] = raw
        chunk_cache = {}
        for policy in policies:
            if policy[0] != name:
                continue
            _, h, q, first, dedup = policy
            if (h, q) not in chunk_cache:
                chunk_cache[h, q] = {item_id: select_chunks(row["queues"], h, q) for item_id, row in raw.items()}
            rows_by_policy[policy] = score_policy(evaluate, questions, chunk_cache[h, q], first, dedup)
        avg_seconds = (time.monotonic() - started) / step
        eta = datetime.now(KST) + timedelta(seconds=avg_seconds * (len(settings) - step))
        print(f"[{step}/{len(settings)}] 검색·채점 완료 | 남은 설정 예상 완료 {eta:%H:%M:%S KST}", flush=True)

    chosen, ranked, scores, eligible = compare_options(rows_by_policy)
    baseline = rows_by_policy[BASELINE]
    candidate = chosen if args.phase == "dev" else candidate
    selected = rows_by_policy[candidate]
    with (out / "grid-results.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        entries = [{**policy_json(policy), **scores[policy], "beats_baseline_with_both_sources_held": policy in eligible}
                   for policy in ranked]
        writer = csv.DictWriter(stream, fieldnames=list(entries[0]))
        writer.writeheader()
        writer.writerows(entries)

    by_case = {}
    for case in sorted({row["case"] for row in baseline}):
        off = [row for row in baseline if row["case"] == case]
        on = [row for row in selected if row["case"] == case]
        by_case[case] = {"baseline": metrics(off), "candidate": metrics(on), "changes": changes(off, on)}
    report = {
        "phase": args.phase, "engine": engine, "embedding": embedding, "data_files_sha256": data_signature,
        "char_limit": CHAR_LIMIT, "ranking_runs": len(settings), "packing_policies": len(policies),
        "eligible_policies": len(eligible), "baseline_policy": policy_json(BASELINE),
        "candidate_policy": policy_json(candidate), "baseline": metrics(baseline), "candidate": metrics(selected),
        "round2_candidate_policy": policy_json(ROUND2), "round2_candidate": scores[ROUND2],
        "round2_export_replay": {
            "baseline": round2_reference(evaluate, questions, raw_by_setting[RANK_BASELINE]),
            "candidate": round2_reference(evaluate, questions, raw_by_setting[RANK_ROUND2]),
        },
        "changes": changes(baseline, selected), "by_rfq": by_case, "run_stats": stats,
    }
    if args.phase == "dev":
        report["history_overlap_ablation"] = overlap_ablation(scores, raw_by_setting)
        report["grouped_dev_holdout"] = grouped_holdout(rows_by_policy)
        write_json(out / "validation-plan.json", {
            "engine": engine, "embedding": embedding, "char_limit": CHAR_LIMIT,
            "baseline": policy_json(BASELINE), "candidate": policy_json(candidate),
            "candidate_retrieval": grid[candidate[0]],
        })
    elif "E07" in by_case and len(by_case) > 1:
        off = [row for row in baseline if row["case"] != "E07"]
        on = [row for row in selected if row["case"] != "E07"]
        report["excluding_E07"] = {"baseline": metrics(off), "candidate": metrics(on), "changes": changes(off, on)}

    write_json(out / "paired-diagnostics.json", {
        label: diagnose(evaluate, questions, raw_by_setting[policy[0]], policy, rows_by_policy[policy])
        for label, policy in (("baseline", BASELINE), ("round2_candidate", ROUND2), ("candidate", candidate))
    })
    report["elapsed_seconds"] = round(time.monotonic() - started, 2)
    write_json(out / f"{args.phase}-report.json", report)
    for label in ("baseline", "round2_candidate", "candidate"):
        score = report[label]
        print(f"{label} | 양쪽 {score['both']}/{score['n']} | 과거 {score['history']} | 현재 {score['current']}"
              f" | 평균 {score['mean_characters']:.1f}자", flush=True)
    return out


if __name__ == "__main__":
    try:
        result = main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"검색 또는 E5 준비 실패. 종료 코드 {exc.returncode}") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc)) from None
    print(f"3차 실험 완료 | {datetime.now(KST):%Y-%m-%d %H:%M:%S KST} | {result}", flush=True)
