"""실제 전달한 검색 청크를 원문 좌표로 채점한다. Python 3.10 이상, 표준 라이브러리."""
import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
MODES = ("history", "current", "mixed")
LEVELS = ("기초", "표준", "도전")
MATCH_MODES = ("reviewed", "strict")


def read_lines(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def covered(start, end, intervals):
    cursor = start
    for left, right in sorted(intervals):
        if right <= cursor:
            continue
        if left > cursor:
            return False
        cursor = right
        if cursor >= end:
            return True
    return False


def valid_range(start, end):
    return type(start) is int and type(end) is int and 0 <= start < end


def evaluate(gold, hits, *, match="reviewed"):
    if match not in MATCH_MODES:
        raise ValueError(f"알 수 없는 채점 방식 {match}")
    intervals = defaultdict(list)
    for hit in hits:
        if not valid_range(hit["start"], hit["end"]):
            raise ValueError(f"잘못된 청크 좌표 {hit}")
        intervals[(hit["path"], hit["sha256"])].append((hit["start"], hit["end"]))

    evidence = gold["evidence"]
    reviewed, strict = set(), set()
    for ref, span in evidence.items():
        ranges = intervals[(span["path"], span["sha256"])]
        if covered(span["start"], span["end"], ranges):
            strict.add(ref)
            reviewed.add(ref)
        elif "required_spans" in span:
            parts = span["required_spans"]
            if parts and all(covered(p["start"], p["end"], ranges) for p in parts):
                reviewed.add(ref)

    found = reviewed if match == "reviewed" else strict
    facts = []
    for fact in gold["required_evidence"]["all_of"]:
        options = [set(alt["all_of"]) for alt in fact["any_of"]]
        sources = sorted({evidence[ref]["source"] for option in options for ref in option})
        facts.append({"id": fact["id"], "sources": sources,
                      "found": any(option <= found for option in options),
                      "strict_found": any(option <= strict for option in options)})
    return {
        "id": gold["id"], "mode": gold["mode"], "difficulty": gold["difficulty"]["level"],
        "complete": all(f["found"] for f in facts), "fact_recall": mean(f["found"] for f in facts),
        "strict_complete": all(f["strict_found"] for f in facts),
        "strict_fact_recall": mean(f["strict_found"] for f in facts),
        "found_evidence": sorted(found), "strict_found_evidence": sorted(strict), "facts": facts,
    }


def summary(results, *, strict=False):
    prefix = "strict_" if strict else ""

    def metrics(rows):
        if not rows:
            return {"n": 0, "complete_rate": None, "mean_fact_recall": None}
        return {"n": len(rows),
                "complete_rate": round(mean(r[prefix + "complete"] for r in rows), 4),
                "mean_fact_recall": round(mean(r[prefix + "fact_recall"] for r in rows), 4)}

    return {"all": metrics(results),
            "mode": {m: metrics([r for r in results if r["mode"] == m]) for m in MODES},
            "difficulty": {d: metrics([r for r in results if r["difficulty"] == d]) for d in LEVELS},
            "mode_difficulty": {
                m: {d: metrics([r for r in results if r["mode"] == m and r["difficulty"] == d])
                    for d in LEVELS} for m in MODES}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=("dev", "validation", "final"))
    parser.add_argument("predictions", type=Path)
    parser.add_argument("--data-root", type=Path, default=ROOT,
                        help="분할 폴더를 담은 배포본 디렉터리 (기본 tools/ 상위)")
    parser.add_argument("--match", choices=MATCH_MODES, default="reviewed")
    parser.add_argument("--top-k", type=int, default=6)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error("top-k는 1 이상")
    directory = args.data_root / args.split
    gold = read_lines(directory / "gold.jsonl")
    submitted = read_lines(args.predictions)
    by_id = {r["id"]: r["hits"] for r in submitted}
    if len(by_id) != len(submitted) or set(by_id) - {r["id"] for r in gold}:
        parser.error("중복 또는 다른 분할의 문항 ID")
    catalog = json.loads((directory / "corpus.json").read_text(encoding="utf-8"))
    scores = []
    for g in gold:
        hits = by_id.get(g["id"], [])[:args.top_k]
        case_sources = catalog["cases"][g["case"]]
        allowed = set(case_sources["history"]) | set(case_sources["current"])
        for hit in hits:
            doc = catalog["files"].get(hit["path"])
            if hit["path"] not in allowed or doc is None or hit["sha256"] != doc["sha256"]:
                parser.error(f"{g['id']}의 검색 범위 또는 문서 버전이 다름 {hit['path']}")
            if not valid_range(hit["start"], hit["end"]) or hit["end"] > doc["characters"]:
                parser.error(f"{g['id']}의 원문 밖의 구간 {hit['start']}, {hit['end']}")
        scores.append(evaluate(g, hits, match=args.match))
    report = {"split": args.split, "top_k": args.top_k, "match": args.match,
              "submitted": len(submitted), "summary": summary(scores),
              "strict_summary": summary(scores, strict=True), "items": scores}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
