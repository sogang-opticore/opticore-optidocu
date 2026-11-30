"""Recreate Task 5-2 retrieval inputs using the published, frozen history candidates."""
import argparse
import json
from pathlib import Path
import sys

TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parents[2]
sys.path.insert(0, str(TOOLS))

from product_hits import CachedEmbedder
from score import evaluate
from optidocu.a_pipeline.retrieval import local_embedder
from search import documents, pack, retrieve

DATA = ROOT / "datasets/automotive-rfq"
SETTINGS = {
    "reference": dict(length=400, overlap=80, rrf=60, limit=6),
    "mixed_alternative": dict(length=200, overlap=40, rrf=20, limit=12),
}


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def row_pair(catalog, questions, embedder):
    question = next(q for q in questions if q["id"] == "B-DEV-CURRENT-027")
    question = dict(question, question="이번 긴급 추가물량의 견적 수량과 실제 확정주문 수량은 각각 얼마야?")
    sources = documents(DATA, catalog, question["case"])
    target = "rfqs/D05/quantity-schedule.md"
    quantity = "추가견적총량2,000개"
    exception = "확정주문0. 기존주문2,000개를 포함한 총4,000개 신규발주라는 뜻이 아닙니다."
    sentence = f"{quantity}, {exception}"
    original = sources[target]
    if original.count(sentence) != 1:
        raise ValueError("Expected one D05 quantity and order exception paragraph")
    table = f"\n\n| 항목 | 내용 |\n|---|---|\n| 수량 | {quantity} |\n| 주문 상태 | {exception} |\n\n"
    for layout, text in (("original", original), ("two_rows", original.replace(sentence, table))):
        sources[target] = text
        for preserve in (False, True):
            hits = retrieve(sources, question, embedder, **SETTINGS["reference"], preserve_rows=preserve)
            sent = pack([], hits)
            ranks = []
            for clue in (quantity, exception):
                missing = set(range(text.index(clue), text.index(clue) + len(clue)))
                rank = None
                for hit in sent:
                    if hit["path"] == target:
                        missing.difference_update(range(hit["start"], hit["end"]))
                    if not missing:
                        rank = hit["rank"]
                        break
                ranks.append(rank)
            print(layout, "row" if preserve else "raw", ranks, sum(h["end"] - h["start"] for h in sent))


def replay(rows, questions, gold):
    expected = {(q["id"], name) for q in questions for name in SETTINGS
                if q["mode"] == "mixed" or (q["mode"] == "current" and name == "reference")}
    if len(rows) != len(expected) or {(r["id"], r["configuration"]) for r in rows} != expected:
        raise ValueError("Frozen candidates do not match the split and configurations")
    by_id = {row["id"]: row for row in gold}
    totals = {}
    for row in rows:
        sent = pack(row["history_candidates"], row["current_candidates"])
        chars = sum(h["end"] - h["start"] for h in sent)
        if sent != row["hits"] or chars != row["chars"]:
            raise ValueError(f"Input assembly mismatch for {row['id']} {row['configuration']}")
        result = evaluate(by_id[row["id"]], sent)
        key = row["configuration"], row["mode"]
        counts = totals.setdefault(key, dict(n=0, current=0, complete=0, characters=0))
        counts["n"] += 1
        counts["current"] += all(f["found"] for f in result["facts"] if "current" in f["sources"])
        counts["complete"] += result["complete"]
        counts["characters"] += chars
    for (name, mode), counts in sorted(totals.items()):
        print(name, mode, counts, "avg_chars", counts["characters"] / counts["n"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--replay", action="store_true", help="verify archived candidates, assembly and scores offline")
    modes.add_argument("--row-pair", action="store_true", help="run the four D05 row layout controls")
    parser.add_argument("--split", choices=("dev", "validation"), default="dev")
    parser.add_argument("--frozen-inputs", type=Path, help="archived split inputs; fresh retrieval reuses only history_candidates")
    parser.add_argument("--work", type=Path, default=ROOT / "artifacts/current-rfq")
    args = parser.parse_args()
    if args.row_pair and args.split != "dev":
        parser.error("the derived D05 row-pair control uses the dev split")
    if not args.row_pair and not args.frozen_inputs:
        parser.error("--frozen-inputs is required for the mixed retrieval comparison")
    directory = DATA / "evaluation/b-retrieval/v1.2" / args.split
    catalog = json.loads((directory / "corpus.json").read_text(encoding="utf-8"))
    questions = records(directory / "questions.jsonl")
    args.work.mkdir(exist_ok=True, parents=True)
    if args.replay:
        replay(records(args.frozen_inputs), questions, records(directory / "gold.jsonl"))
        return
    cache = "row-pair.sqlite3" if args.row_pair else f"{args.split}-vectors.sqlite3"
    embedder = CachedEmbedder(local_embedder(), args.work / cache)
    if args.row_pair:
        row_pair(catalog, questions, embedder)
        return

    history = {row["id"]: row["history_candidates"] for row in records(args.frozen_inputs)
               if row["mode"] == "mixed" and row["configuration"] == "reference"}
    rows = []
    for q in sorted(questions, key=lambda q: (q["case"], q["id"])):
        if q["mode"] not in {"current", "mixed"}:
            continue
        sources = documents(DATA, catalog, q["case"])
        groups = history[q["id"]] if q["mode"] == "mixed" else []
        for name, settings in SETTINGS.items():
            if name == "mixed_alternative" and q["mode"] != "mixed":
                continue
            current = retrieve(sources, q, embedder, **settings)
            sent = pack(groups, current)
            rows.append(dict(id=q["id"], mode=q["mode"], configuration=name, current_candidates=current,
                             history_candidates=groups, hits=sent, chars=sum(h["end"] - h["start"] for h in sent)))
    destination = args.work / f"{args.split}-inputs.jsonl"
    with destination.open("w", encoding="utf-8") as out:
        for row in rows:
            print(json.dumps(row, separators=(",", ":")), file=out)
    print(f"{len(rows)} rows in {destination}")


if __name__ == "__main__":
    main()
