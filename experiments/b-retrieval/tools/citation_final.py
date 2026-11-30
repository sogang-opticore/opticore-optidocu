"""실험 6-5 · 최종 결과표 — 조건마다 근거 단계(① 검색 · ② 필터 뒤 · ③ 모델 입력)와 실제 답(모든 사실 맞음)을 한 표로 낸다.

    python experiments/b-retrieval/tools/citation_final.py artifacts/b-retrieval/exp6/6-5 --split validation \\
        --conditions current=current/cur,common=common/cur,v2=final/v2m14,v1=final/v1m14 --base current --main v2

조건 값 = <citation_hits 결과 폴더>/<citation_scope 이름>. 답은 같은 폴더의 answers-<조건>.jsonl · judge-<조건>.jsonl.
- 유형별(과거 · 현재 · 혼합), RFQ별 득실(main 대 base), 질문이 사례를 지목함 / 안 함(사례 번호 · 요청번호), E07 포함 · 제외
- ③ 은 scope 의 core(현행 · 공통, 문장 8) 또는 pm1(최종, 앞뒤 + 표 이웃 행) — 조건 이름이 current · common 이면 core
"""
from __future__ import annotations

import argparse
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path.insert(0, str(TOOLS))

import score as SC  # noqa: E402

NAMED = re.compile(r"(?<![A-Za-z0-9])(?:H\d{2}|REQ-[A-Z]+-\d{4}-\d{4})(?![A-Za-z0-9])", re.I)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path)
    parser.add_argument("--split", default="validation")
    parser.add_argument("--conditions", required=True)
    parser.add_argument("--base", default="current")
    parser.add_argument("--main", default="v2")
    parser.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
    args = parser.parse_args(argv)
    directory = args.data_root / args.split
    gold = {g["id"]: g for g in SC.read_lines(directory / "gold.jsonl")}
    questions = {q["id"]: q for q in SC.read_lines(directory / "questions.jsonl")}
    conditions = dict(item.split("=") for item in args.conditions.split(","))
    ok = lambda j: bool(j and all(f["verdict"] == "맞음" for f in j["result"]["facts"]))
    wrong = lambda j: bool(j and any(f["verdict"] == "틀림" for f in j["result"]["facts"]))
    table, per_q = [], {}
    for name, spec in conditions.items():
        folder, scope_name = spec.rsplit("/", 1)
        folder = args.out / folder
        stage = {}
        for st in ("stage1", "stage2"):
            hits = {r["id"]: r["hits"] for r in SC.read_lines(folder / f"{st}.jsonl")}
            stage[st] = {i: SC.evaluate(g, hits[i])["complete"] for i, g in gold.items()}
        method = "core" if name in ("current", "common") else "pm1"
        scope = {r["id"]: r for r in SC.read_lines(folder / f"scope-{scope_name}.jsonl")}
        stage["stage3"] = {i: scope[i]["methods"][method]["complete"] for i in gold}
        answers = {a["id"]: a for a in SC.read_lines(args.out / f"answers-{name}.jsonl")}
        judged = {j["key"].split(":", 1)[1]: j for j in SC.read_lines(args.out / f"judge-{name}.jsonl")}
        correct = {i: bool(answers[i]["answer"].strip()) and ok(judged.get(i)) for i in gold}
        per_q[name] = {"answer": correct, **stage}
        facts = sum(sum(f["verdict"] == "맞음" for f in judged[i]["result"]["facts"]) for i in gold
                    if answers[i]["answer"].strip() and i in judged)
        total_facts = sum(len(g["required_evidence"]["all_of"]) for g in gold.values())
        flags = defaultdict(int)
        for i in gold:
            j = judged.get(i) if answers[i]["answer"].strip() else None
            if j:
                for k in ("number_error", "condition_error", "source_mixup"):
                    flags[k] += bool(j["result"].get(k))
                flags["wrong"] += wrong(j)
        tokens = [a["usage"].get("prompt_tokens", 0) for a in answers.values() if a.get("usage")]
        durations = sorted(a["duration_ms"] for a in answers.values() if a.get("duration_ms"))
        by_mode = {m: sum(correct[i] for i in gold if gold[i]["mode"] == m) for m in ("history", "current", "mixed")}
        table.append(
            f"| {name} | {sum(stage['stage1'].values()) / 1.5:.1f}% | {sum(stage['stage2'].values()) / 1.5:.1f}% | "
            f"{sum(stage['stage3'].values()) / 1.5:.1f}% | **{sum(correct.values()) / 1.5:.1f}%** | "
            f"{by_mode['history'] * 2} · {by_mode['current'] * 2} · {by_mode['mixed'] * 2}% | {facts / total_facts:.0%} | "
            f"{flags['wrong']} | {flags['number_error']} · {flags['condition_error']} · {flags['source_mixup']} | "
            f"{statistics.median(tokens):,.0f} | {statistics.median(durations) / 1000:.1f} / "
            f"{durations[max(0, int(len(durations) * 0.95) - 1)] / 1000:.1f} s |")
    lines = [f"# 실험 6-5 최종 결과 · {args.split} {len(gold)}문항\n",
             "| 조건 | ① 검색 | ② 필터 뒤 | ③ 모델 입력 | 답: 모든 사실 맞음 | 과거 · 현재 · 혼합 | 사실 맞음 | 틀린 사실 문항 | "
             "수치 · 조건 오류 · 출처 혼동 | 입력 토큰 중앙 | 응답 p50 / p95 |",
             "|---|---|---|---|---|---|---|---|---|---|---|", *table]
    base, main = per_q[args.base]["answer"], per_q[args.main]["answer"]
    lines.append(f"\n## RFQ별 답 득실 ({args.main} 대 {args.base})\n")
    lines.append(f"| RFQ | 문항 | {args.base} | {args.main} | 새로 맞힘 | 잃음 |")
    lines.append("|---|---|---|---|---|---|")
    for case in sorted({g["case"] for g in gold.values()}):
        ids = [i for i, g in gold.items() if g["case"] == case]
        lines.append(f"| {case} | {len(ids)} | {sum(base[i] for i in ids)} | {sum(main[i] for i in ids)} | "
                     f"{sum(main[i] and not base[i] for i in ids)} | {sum(base[i] and not main[i] for i in ids)} |")
    named = {i for i in gold if NAMED.search(questions[i]["question"])}
    lines.append("\n## 질문이 사례를 지목함 / 안 함 (과거 · 혼합, 답: 모든 사실 맞음)\n")
    lines.append("| 조건 | 지목함 | 지목 안 함 |")
    lines.append("|---|---|---|")
    hm = [i for i, g in gold.items() if g["mode"] != "current"]
    a_ids, b_ids = [i for i in hm if i in named], [i for i in hm if i not in named]
    for name in conditions:
        c = per_q[name]["answer"]
        lines.append(f"| {name} | {sum(c[i] for i in a_ids)}/{len(a_ids)} ({sum(c[i] for i in a_ids) / max(1, len(a_ids)):.0%}) | "
                     f"{sum(c[i] for i in b_ids)}/{len(b_ids)} ({sum(c[i] for i in b_ids) / max(1, len(b_ids)):.0%}) |")
    if any(g["case"] == "E07" for g in gold.values()):
        rest = [i for i, g in gold.items() if g["case"] != "E07"]
        lines.append("\n## E07 포함 · 제외 (답: 모든 사실 맞음)\n")
        lines.append("| 조건 | 전체 | E07 제외 |")
        lines.append("|---|---|---|")
        for name in conditions:
            c = per_q[name]["answer"]
            lines.append(f"| {name} | {sum(c.values())}/{len(gold)} ({sum(c.values()) / len(gold):.1%}) | "
                         f"{sum(c[i] for i in rest)}/{len(rest)} ({sum(c[i] for i in rest) / len(rest):.1%}) |")
    report = "\n".join(lines) + "\n"
    (args.out / f"final-{args.split}.md").write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
