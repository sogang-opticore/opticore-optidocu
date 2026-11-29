"""citation_hits.py 결과 폴더를 채점해 NUM5 실험 3 의 표를 낸다(정답은 이 단계에서만 연다).

    python experiments/b-retrieval/tools/citation_report.py artifacts/b-retrieval/citation/common

- 지점별(① 검색 · ② 필터 뒤 · ③ 선택기마다) 완전 회수 · 평균 사실 회수 — 전체 · 유형별 · 출처별 사실
- ② 에서 찾은 필수 사실 중 ③ 에도 남은 비율(문장 선택 생존율) — 출처별
- 선택기 짝 비교: A만 성공 / B만 성공 / 둘 다 / 둘 다 실패(문항 · 사실), 결합이 단독 손실을 되찾은 수
- --json 으로 문항별 승패표를 남긴다(실험 5 라우터의 입력)
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import score as SC  # noqa: E402

DATA = TOOLS.parents[2] / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2"
MODES = ("history", "current", "mixed")


def load(folder: Path, split: str, match: str):
    gold = {g["id"]: g for g in SC.read_lines(DATA / split / "gold.jsonl")}
    stages = {}
    for path in sorted(folder.glob("stage*.jsonl")):
        hits = {r["id"]: r["hits"] for r in SC.read_lines(path)}
        if set(hits) != set(gold):
            raise SystemExit(f"{path.name}: 제출 문항이 {len(hits)}개 — 150개가 아니다")
        stages[path.stem] = {i: SC.evaluate(g, hits[i], match=match) for i, g in gold.items()}
    return gold, stages


def fact_found(result: dict) -> dict[str, bool]:
    return {f["id"]: f["found"] for f in result["facts"]}


def fact_sources(result: dict) -> dict[str, str]:
    return {f["id"]: "+".join(f["sources"]) for f in result["facts"]}


def table(gold, stages) -> list[str]:
    out = ["| 지점 | 완전 회수 | 과거 | 현재 | 혼합 | 평균 사실 회수 | 과거 사실 | 현재 사실 |", "|---|---|---|---|---|---|---|---|"]
    for name, res in stages.items():
        by = {m: sum(r["complete"] for i, r in res.items() if gold[i]["mode"] == m) for m in MODES}
        facts = Counter()
        for r in res.values():
            for f in r["facts"]:
                key = "history" if f["sources"] == ["history"] else "current" if f["sources"] == ["current"] else "both"
                facts[(key, f["found"])] += 1
        rate = lambda k: f"{facts[(k, True)]}/{facts[(k, True)] + facts[(k, False)]}"
        mean = sum(r["fact_recall"] for r in res.values()) / len(res)
        out.append(f"| {name} | {sum(r['complete'] for r in res.values())}/150 | {by['history']} | {by['current']} | "
                   f"{by['mixed']} | {mean:.3f} | {rate('history')} | {rate('current')} |")
    return out


def survival(stages, selector: str) -> str:
    before, after = stages["stage2"], stages[f"stage3-{selector}"]
    kept, total = Counter(), Counter()
    for i, r in before.items():
        found2, found3, src = fact_found(r), fact_found(after[i]), fact_sources(r)
        for fid, ok in found2.items():
            if ok:
                total[src[fid]] += 1
                kept[src[fid]] += found3[fid]
    parts = [f"{s} {kept[s]}/{total[s]}" for s in sorted(total)]
    return f"{selector}: " + " · ".join(parts) + f" · 전체 {sum(kept.values())}/{sum(total.values())}"


def pair(gold, stages, a: str, b: str) -> tuple[list[str], dict]:
    ra, rb = stages[f"stage3-{a}"], stages[f"stage3-{b}"]
    q, f = Counter(), Counter()
    only = {a: [], b: []}
    for i in gold:
        key = (ra[i]["complete"], rb[i]["complete"])
        q[key] += 1
        if key == (True, False):
            only[a].append(i)
        elif key == (False, True):
            only[b].append(i)
        fa, fb = fact_found(ra[i]), fact_found(rb[i])
        for fid in fa:
            f[(fa[fid], fb[fid])] += 1
    lines = [f"| {a} vs {b} | {a}만 | {b}만 | 둘 다 | 둘 다 실패 |", "|---|---|---|---|---|",
             f"| 문항 | {q[(True, False)]} | {q[(False, True)]} | {q[(True, True)]} | {q[(False, False)]} |",
             f"| 사실 | {f[(True, False)]} | {f[(False, True)]} | {f[(True, True)]} | {f[(False, False)]} |"]
    return lines, only


REASONS = ("후보에 없음", "240자 절단", "여러 문장 필요", "선택에서 밀림")


def losses(folder: Path, gold, stages, selector: str):
    """② 에서 찾았는데 ③ 에서 잃은 필수 사실을 까닭별로 나눈다(후보 문장 기록 candidates.jsonl 사용)."""
    cands = {r["id"]: r for r in SC.read_lines(folder / "candidates.jsonl")}
    picked = {r["id"]: r for r in SC.read_lines(folder / "questions.jsonl")}
    before, after = stages["stage2"], stages[f"stage3-{selector}"]
    counts, examples = Counter(), {}
    for qid, g in gold.items():
        lost = [f for f, f3 in zip(before[qid]["facts"], after[qid]["facts"]) if f["found"] and not f3["found"]]
        if not lost:
            continue
        found2 = set(before[qid]["found_evidence"])
        chosen = {(x["eid"], x["text"]) for x in picked[qid]["selected"][selector]}
        seats = Counter(x["source"] for x in picked[qid]["selected"][selector])
        for fact in lost:
            spec = next(f for f in g["required_evidence"]["all_of"] if f["id"] == fact["id"])
            alt = next((a["all_of"] for a in spec["any_of"] if set(a["all_of"]) <= found2), spec["any_of"][0]["all_of"])
            worst = 3
            for ref in alt:
                e = g["evidence"][ref]
                rows = cands[qid]["sources"].get(e["source"], [])
                targets = [(p["start"], p["end"]) for p in e.get("required_spans", [])] or [(e["start"], e["end"])]
                for start, end in targets:
                    over = [r for r in rows if any(p == e["path"] and a < end and start < b for p, a, b in r["spans"])]
                    single = [r for r in over if any(p == e["path"] and a <= start and end <= b for p, a, b in r["spans"])]
                    if not over:
                        worst = min(worst, 0)
                    elif not single:
                        union = sorted((a, b) for r in over for p, a, b in r["spans"] if p == e["path"])
                        worst = min(worst, 2 if SC.covered(start, end, union) else (1 if any(r["truncated"] for r in over) else 2))
                    elif not any((r["eid"], r["text"]) in chosen for r in single):
                        worst = min(worst, 3)
            reason = REASONS[worst]
            src = "+".join(fact["sources"])
            seat = f"{seats.get(src, 0)}자리" if src in seats else "자리 없음"
            counts[(src, reason)] += 1
            examples.setdefault(reason, []).append(f"{qid}/{fact['id']}({src}, {seat})")
    return counts, examples


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--split", default="dev")
    parser.add_argument("--match", choices=SC.MATCH_MODES, default="reviewed")
    parser.add_argument("--json", type=Path, help="문항별 승패표(JSON)")
    parser.add_argument("--losses", action="store_true", help="② → ③ 에서 잃은 사실의 까닭(candidates.jsonl 필요)")
    args = parser.parse_args(argv)
    gold, stages = load(args.folder, args.split, args.match)
    selectors = [s.split("-", 1)[1] for s in stages if s.startswith("stage3-")]
    print(f"# {args.folder.name} · {args.match}\n")
    print("\n".join(table(gold, stages)))
    print("\n## 문장 선택 생존율 (② 에서 찾은 필수 사실 중 ③ 에도 남은 수)\n")
    for s in selectors:
        print("- " + survival(stages, s))
    record = {}
    for a, b in (("lexical", "semantic"), ("lexical", "fusion"), ("semantic", "fusion"), ("lexical", "rerank"),
                 ("fusion", "rerank"), ("semantic", "rerank")):
        if a in selectors and b in selectors:
            lines, only = pair(gold, stages, a, b)
            print("\n" + "\n".join(lines))
            print(f"\n- {a}만 성공: {', '.join(only[a]) or '없음'}\n- {b}만 성공: {', '.join(only[b]) or '없음'}")
            record[f"{a}_vs_{b}"] = only
    if args.losses and (args.folder / "candidates.jsonl").exists():
        print("\n## ② → ③ 에서 잃은 필수 사실의 까닭\n")
        print("| 선택기 | 출처 | " + " | ".join(REASONS) + " |")
        print("|---|---|" + "---|" * len(REASONS))
        for sel in selectors:
            counts, examples = losses(args.folder, gold, stages, sel)
            for src in sorted({k[0] for k in counts}):
                print(f"| {sel} | {src} | " + " | ".join(str(counts[(src, r)]) for r in REASONS) + " |")
            if sel == "lexical":
                for reason in REASONS:
                    print(f"\n- lexical · {reason}: " + ", ".join(examples.get(reason, [])[:8]))
    if args.json:
        rows = {i: {"mode": gold[i]["mode"], **{name: res[i]["complete"] for name, res in stages.items()}} for i in gold}
        args.json.write_text(json.dumps({"pairs": record, "items": rows}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
