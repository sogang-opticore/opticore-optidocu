"""NUM5 실험 5 — 정밀 문장 선택기를 부를 질문을 고르는 라우터. citation_hits.py 결과 폴더를 쓴다.

    python experiments/b-retrieval/tools/citation_router.py artifacts/b-retrieval/citation/product --precise fusion,rerank

- 신호는 문장을 고르는 시점에 볼 수 있는 값만 쓴다(questions.jsonl 의 signals — 낱말 점수 분포 · 번호에만 걸린 후보).
  정답은 규칙을 고른 뒤 채점할 때만 연다.
- 규칙 후보: 경계 동점(n번째와 n+1번째 낱말 점수가 같음) · 1·2위 점수 차 ≤ t · 최고 점수 ≤ t · 낱말이 닿은 후보가 자리보다
  적음 · 번호에만 걸린 후보 ≥ t, 그 합집합. 라우터가 참이면 정밀 선택기, 아니면 현행(lexical).
- RFQ 8건 가운데 한 건씩 빼고 나머지 7건에서 규칙을 고른 뒤(완전 회수 최대 → 호출 비율 최소 → 규칙 차례) 뺀 건에 적용한다.
- 지연은 질문마다 잰 선택 시간(ms)으로 계산한다: 라우터 = 현행 + (부르면) 정밀.
"""
from __future__ import annotations

import argparse
import statistics
import sys
from collections import Counter
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import score as SC  # noqa: E402

DATA = TOOLS.parents[2] / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2"


def features(row: dict) -> dict:
    sig = row.get("signals", {}).values()
    return {"tie": any(s["cutoff_tie"] for s in sig),
            "gap": min((s["gap12"] for s in sig), default=99),
            "maxlex": min((s["max_lex"] for s in sig), default=99),
            "short": any(s["positive"] < s["n"] for s in sig if s["n"]),
            "codeonly": max((s["code_only"] for s in sig), default=0)}


RULES = [("항상 현행", lambda f: False), ("항상 정밀", lambda f: True), ("경계 동점", lambda f: f["tie"]),
         *[(f"1·2위 차 ≤ {t}", lambda f, t=t: f["gap"] <= t) for t in (0, 1, 2)],
         *[(f"최고 점수 ≤ {t}", lambda f, t=t: f["maxlex"] <= t) for t in (1, 2, 3)],
         ("자리보다 적게 닿음", lambda f: f["short"]),
         *[(f"번호에만 걸림 ≥ {t}", lambda f, t=t: f["codeonly"] >= t) for t in (1, 2)],
         ("경계 동점 또는 자리보다 적게", lambda f: f["tie"] or f["short"]),
         ("경계 동점 또는 번호에만 ≥ 1", lambda f: f["tie"] or f["codeonly"] >= 1),
         ("1·2위 차 ≤ 1 또는 번호에만 ≥ 1", lambda f: f["gap"] <= 1 or f["codeonly"] >= 1)]


def ms(values):
    ordered = sorted(values)
    return f"{statistics.median(ordered):.0f} / {ordered[max(0, int(len(ordered) * 0.95) - 1)]:.0f}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--split", default="dev")
    parser.add_argument("--precise", default="semantic,fusion,rerank")
    args = parser.parse_args(argv)
    gold = {g["id"]: g for g in SC.read_lines(DATA / args.split / "gold.jsonl")}
    rows = {r["id"]: r for r in SC.read_lines(args.folder / "questions.jsonl")}
    feats = {i: features(r) for i, r in rows.items()}
    cases = sorted({g["case"] for g in gold.values()})

    def outcome(kind):
        hits = {r["id"]: r["hits"] for r in SC.read_lines(args.folder / f"stage3-{kind}.jsonl")}
        return {i: SC.evaluate(g, hits[i])["complete"] for i, g in gold.items()}
    lexical = outcome("lexical")
    print(f"# 실험 5 라우터 · {args.folder.name}\n")
    print("| 정밀 선택기 | 조건 | 완전 회수 | 과거 | 현재 | 혼합 | 현행 대비 회복 / 손실 | 정밀 호출 | 선택 지연 p50 / p95 (ms) |")
    print("|---|---|---|---|---|---|---|---|---|")
    for precise in [p for p in args.precise.split(",") if p]:
        if not (args.folder / f"stage3-{precise}.jsonl").exists():
            continue
        better = outcome(precise)

        def result(rule, ids):
            return {i: better[i] if rule(feats[i]) else lexical[i] for i in ids}
        decided, chosen_rules = {}, []
        for held in cases:
            train = [i for i in gold if gold[i]["case"] != held]
            best = max(RULES, key=lambda r: (sum(result(r[1], train).values()),
                                             -sum(r[1](feats[i]) for i in train) / len(train), -RULES.index(r)))
            chosen_rules.append(best[0])
            for i in (i for i in gold if gold[i]["case"] == held):
                decided[i] = best[1](feats[i])
        conditions = {"항상 현행": {i: False for i in gold}, "항상 정밀": {i: True for i in gold}, "라우터(RFQ 하나씩 빼기)": decided}
        for name, route in conditions.items():
            done = {i: better[i] if route[i] else lexical[i] for i in gold}
            by = {m: sum(done[i] for i in gold if gold[i]["mode"] == m) for m in ("history", "current", "mixed")}
            gained = [i for i in gold if done[i] and not lexical[i]]
            lost = [i for i in gold if lexical[i] and not done[i]]
            latency = [rows[i]["ms"]["lexical"] + (rows[i]["ms"][precise] if route[i] else 0) for i in gold] \
                if all("ms" in rows[i] for i in gold) else []
            print(f"| {precise} | {name} | {sum(done.values())}/150 | {by['history']} | {by['current']} | {by['mixed']} | "
                  f"+{len(gained)} / −{len(lost)} | {sum(route.values()) / 150:.0%} | {ms(latency) if latency else '—'} |")
        print(f"\n- {precise} 라우터가 겹마다 고른 규칙: {dict(Counter(chosen_rules))}")
        fixed = {name: sum(result(rule, list(gold)).values()) for name, rule in RULES}
        top = sorted(fixed.items(), key=lambda kv: -kv[1])[:4]
        print(f"- 참고(150문항 전체에서 고르면 낙관적): " + " · ".join(f"{k} {v}" for k, v in top) + "\n")


if __name__ == "__main__":
    main()
