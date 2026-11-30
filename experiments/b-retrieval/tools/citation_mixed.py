"""실험 6 · 혼합 질문 네 칸 표 — 결과 폴더마다 혼합 50문항을 양쪽 / 과거만 / 현재만 / 양쪽 실패로 센다.

    python experiments/b-retrieval/tools/citation_mixed.py artifacts/b-retrieval/exp6/6-2/asm-* --scope v1

- ① 검색 · ② 필터 뒤: citation_hits 의 stage1 · stage2
- 2,400자: ② 조각 원문을 과거 먼저 · 현재는 검색 순위대로 · 같은 구간은 한 번 · 2,400자까지(실험 1 · 2 조립 규칙)
- ③ 모델 입력: citation_scope 의 ②(앞뒤 한 문장 · 표 이웃 행) — scope-<이름>.jsonl 이 있으면
- 전체 150문항의 ③ 완전 회수도 함께 낸다.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path.insert(0, str(TOOLS))

import score as SC  # noqa: E402
from citation_hits import merge_whitespace  # noqa: E402

BUDGET = 2400


def assemble(hits: list[dict], limit: int = BUDGET) -> list[dict]:
    out, used, seen = [], 0, []
    for h in sorted(hits, key=lambda h: 0 if h["source"] == "history" else 1):
        a, b = h["start"], h["end"]
        for p, x, y in seen:
            if p == h["path"] and x <= a < y:
                a = y
        if a >= b or used >= limit:
            continue
        b = min(b, a + limit - used)
        used += b - a
        seen.append((h["path"], a, b))
        out.append({**h, "start": a, "end": b})
    return out


def sides(g: dict, hits: list[dict]) -> tuple[bool, bool]:
    r = SC.evaluate(g, hits)
    found = {s: all(f["found"] for f in r["facts"] if f["sources"] == [s]) for s in ("history", "current")}
    return found["history"], found["current"]


def cell(h: bool, c: bool) -> str:
    return "양쪽" if h and c else "과거만" if h else "현재만" if c else "실패"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--scope", default="v1")
    parser.add_argument("--split", default="dev")
    parser.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
    parser.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq")
    args = parser.parse_args(argv)
    raw: dict[str, str] = {}
    gold = {g["id"]: g for g in SC.read_lines(args.data_root / args.split / "gold.jsonl")}
    mixed = [i for i, g in gold.items() if g["mode"] == "mixed"]
    print("| 결과 | ① 양쪽 / 과거만 / 현재만 / 실패 | ② 양쪽 / 과거만 / 현재만 / 실패 | 2,400자 양쪽 · 과거 쪽 · 현재 쪽 | "
          "③ 양쪽 / 과거만 / 현재만 / 실패 | ③ 전체 150 |")
    print("|---|---|---|---|---|---|")
    rows = {}
    for folder in args.folders:
        if not (folder / "stage2.jsonl").exists():
            continue
        line = [folder.name]
        record = {}
        for stage in ("stage1", "stage2"):
            hits = {r["id"]: r["hits"] for r in SC.read_lines(folder / f"{stage}.jsonl")}
            counts = {"양쪽": 0, "과거만": 0, "현재만": 0, "실패": 0}
            for i in mixed:
                counts[cell(*sides(gold[i], hits[i]))] += 1
            record[stage] = counts
            line.append(" / ".join(str(counts[k]) for k in ("양쪽", "과거만", "현재만", "실패")))
        hits = {r["id"]: r["hits"] for r in SC.read_lines(folder / "stage2.jsonl")}
        h_ok = c_ok = both = 0
        for i in mixed:
            h, c = sides(gold[i], assemble(hits[i]))
            h_ok, c_ok, both = h_ok + h, c_ok + c, both + (h and c)
        record["budget"] = {"both": both, "history": h_ok, "current": c_ok}
        line.append(f"{both} · {h_ok} · {c_ok}")
        scope_path = folder / f"scope-{args.scope}.jsonl"
        if scope_path.exists():
            scope = {r["id"]: r for r in SC.read_lines(scope_path)}
            counts = {"양쪽": 0, "과거만": 0, "현재만": 0, "실패": 0}
            catalog = json.loads((args.data_root / args.split / "corpus.json").read_text(encoding="utf-8"))
            for i in mixed:
                m = scope[i]["methods"]["pm1"]
                spans = [s for c in m["core"] for s in c["spans"]] + [s for x in m["added"] for s in x["spans"]]
                hits3 = [{"path": p, "sha256": catalog["files"][p]["sha256"], "start": a, "end": b} for p, a, b in spans]
                for h in hits3:
                    if h["path"] not in raw:
                        raw[h["path"]] = (args.dataset_root / h["path"]).read_text(encoding="utf-8")
                hits3 = merge_whitespace(hits3, raw)       # 이웃 문장 사이 공백을 잇는다(기록 #7)
                counts[cell(*sides(gold[i], hits3))] += 1
            total = sum(r["methods"]["pm1"]["complete"] for r in scope.values())
            record["stage3"] = counts
            record["stage3_total"] = total
            line.append(" / ".join(str(counts[k]) for k in ("양쪽", "과거만", "현재만", "실패")))
            line.append(f"{total} ({total / 1.5:.1f}%)")
        else:
            line += ["—", "—"]
        rows[folder.name] = record
        print("| " + " | ".join(line) + " |")
    out = args.folders[0].parent / "mixed-table.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
