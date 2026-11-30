"""실험 6 · 답 채점 — 챗봇 답을 예상 답의 필수 사실마다 맞음 / 틀림 / 빠짐으로 매긴다(LLM 채점 + 수치 대조).

    python experiments/b-retrieval/tools/citation_judge.py prepare --out artifacts/b-retrieval/exp6/6-0 --condition sentence
    # 서버: citation_llm.py judge-calls-<조건>.jsonl --out judge-<조건>.jsonl
    python experiments/b-retrieval/tools/citation_judge.py score --out artifacts/b-retrieval/exp6/6-0 --conditions sentence,chunk

- LLM 채점은 고정 지시문(INSTRUCTION)과 응답 형식(Verdict)을 쓴다. 답이 비었으면(근거 없음) 부르지 않고 모든 사실을 「빠짐」으로 둔다.
- 수치 대조: 필수 사실의 수치(answer.numbers)가 답에 모두 있는가. LLM 채점이 「맞음」인데 수치가 빠졌거나, 「틀림/빠짐」인데
  수치가 다 있으면 사람 확인 목록에 올린다. 무작위 10%도 함께 올린다(고정 시드).
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(TOOLS))

INSTRUCTION = """너는 사내 챗봇 답의 채점자다. 입력에 질문 · 예상 답 · 필수 사실 목록(facts) · 챗봇 답(answer)이 있다.
필수 사실마다 verdict 를 하나 고른다.
- 맞음: 챗봇 답이 그 사실을 맞게 말했다. 표현이 달라도 뜻(대상 · 수치 · 단위 · 조건)이 같으면 맞음이다.
- 틀림: 챗봇 답이 그 사실을 다르게 말했다(수치 · 단위 · 대상 · 조건이 어긋남, 반대로 말함).
- 빠짐: 챗봇 답에 그 사실이 없다.
예상 답에 없는 내용을 챗봇이 더 말한 것은 사실 판정에 넣지 않는다. 다만 아래 표시는 챗봇 답 전체를 보고 정한다.
- number_error: 챗봇 답의 수치 · 단위가 예상 답과 어긋나면 true
- condition_error: 조건 · 예외 · 부정(확약 아님, 희망일, 별도 협의 등)을 빠뜨리거나 반대로 말했으면 true
- source_mixup: 과거 사례의 내용을 이번 RFQ 의 내용처럼(또는 그 반대로) 말했으면 true
reason 은 한국어 한 문장으로 짧게 쓴다. JSON 만 낸다."""


class FactVerdict(BaseModel):
    id: str = Field(description="필수 사실 id(f1 꼴)")
    verdict: Literal["맞음", "틀림", "빠짐"]
    reason: str = Field(description="판정 까닭 한 문장")


class Verdict(BaseModel):
    facts: list[FactVerdict]
    number_error: bool
    condition_error: bool
    source_mixup: bool


def prepare(args):
    import score as SC
    directory = args.data_root / args.split
    gold = {g["id"]: g for g in SC.read_lines(directory / "gold.jsonl")}
    questions = {q["id"]: q for q in SC.read_lines(directory / "questions.jsonl")}
    answers = list(SC.read_lines(args.out / f"answers-{args.condition}.jsonl"))
    calls = []
    for a in answers:
        if not a["answer"].strip():
            continue
        g = gold[a["id"]]
        calls.append({"key": a["key"], "stage": "eval.judge", "instruction": "citation_judge:INSTRUCTION",
                      "schema": "citation_judge:Verdict",
                      "payload": {"question": questions[a["id"]]["question"], "expected_answer": g["expected_answer"],
                                  "facts": [{"id": f["id"], "claim": f["claim"]} for f in g["required_evidence"]["all_of"]],
                                  "answer": a["answer"]}})
    (args.out / f"judge-calls-{args.condition}.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in calls), encoding="utf-8")
    print(json.dumps({"condition": args.condition, "answers": len(answers), "judge_calls": len(calls)}, ensure_ascii=False))


def score(args):
    import score as SC
    from optidocu.b_pipeline.answer import numbers
    directory = args.data_root / args.split
    gold = {g["id"]: g for g in SC.read_lines(directory / "gold.jsonl")}
    rng = random.Random(20261201)
    lines = ["| 조건 | 문항 | 답함 | 사실 맞음 | 사실 틀림 | 사실 빠짐 | 모든 사실 맞음 | 수치 오류 | 조건 오류 | 출처 혼동 | "
             "근거 입력 완전 | 인용이 정답 근거 | 입력 토큰 중앙 | 응답 시간 p50 / p95 |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    review, by_condition = [], {}
    for condition in args.conditions.split(","):
        answers = {a["key"]: a for a in SC.read_lines(args.out / f"answers-{condition}.jsonl")}
        path = args.out / f"judge-{condition}.jsonl"
        judged = {j["key"]: j for j in SC.read_lines(path)} if path.exists() else {}
        facts = {"맞음": 0, "틀림": 0, "빠짐": 0}
        perfect = flags_n = flags_c = flags_s = 0
        per_mode = {}
        for key, a in answers.items():
            g = gold[a["id"]]
            claims = {f["id"]: f["claim"] for f in g["required_evidence"]["all_of"]}
            verdict = (judged.get(key) or {}).get("result") if a["answer"].strip() else None
            labels = {f["id"]: f["verdict"] for f in (verdict or {}).get("facts", [])} if verdict else {}
            labels = {fid: labels.get(fid, "빠짐") for fid in claims}
            for fid, lab in labels.items():
                facts[lab] += 1
                has_numbers = numbers(claims[fid]) <= numbers(a["answer"]) if numbers(claims[fid]) else None
                if has_numbers is not None and ((lab == "맞음") != has_numbers) and a["answer"].strip():
                    review.append(f"{key}/{fid} LLM {lab} · 수치 {'있음' if has_numbers else '빠짐'}")
            ok = all(lab == "맞음" for lab in labels.values())
            perfect += ok
            per_mode.setdefault(a["mode"], []).append(ok)
            if verdict:
                flags_n += verdict.get("number_error", False)
                flags_c += verdict.get("condition_error", False)
                flags_s += verdict.get("source_mixup", False)
        sample = rng.sample(sorted(answers), max(1, len(answers) // 10))
        review += [f"{k} 무작위 확인" for k in sample]
        rows = list(answers.values())
        tokens = [r["usage"].get("prompt_tokens", 0) for r in rows if r.get("usage")]
        durations = sorted(r["duration_ms"] for r in rows if r.get("duration_ms"))
        total = sum(facts.values())
        p95 = durations[max(0, int(len(durations) * 0.95) - 1)] if durations else 0
        by_condition[condition] = {"perfect": perfect, "facts": facts, "per_mode": {m: sum(v) for m, v in per_mode.items()}}
        lines.append(f"| {condition} | {len(rows)} | {sum(1 for r in rows if r['answer'].strip())} | "
                     f"{facts['맞음']}/{total} ({facts['맞음'] / max(1, total):.0%}) | {facts['틀림']} | {facts['빠짐']} | "
                     f"{perfect}/{len(rows)} ({perfect / max(1, len(rows)):.0%}) | {flags_n} | {flags_c} | {flags_s} | "
                     f"{sum(r['evidence_complete'] for r in rows)}/{len(rows)} | "
                     f"{sum(r['cited_on_gold'] for r in rows)}/{sum(r['cited'] for r in rows)} | "
                     f"{statistics.median(tokens) if tokens else '—'} | "
                     f"{statistics.median(durations) / 1000 if durations else 0:.1f} s / {p95 / 1000:.1f} s |")
    lines.append("\n**유형별 모든 사실 맞음** — " + " · ".join(
        f"{c}: " + ", ".join(f"{m} {v}" for m, v in sorted(d["per_mode"].items())) for c, d in by_condition.items()))
    lines.append("\n**사람 확인 목록**\n" + "\n".join(f"- {r}" for r in review))
    report = "\n".join(lines) + "\n"
    (args.out / "judge-report.md").write_text(report, encoding="utf-8")
    print(report)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "score"):
        p = sub.add_parser(name)
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--split", default="dev")
        p.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
        if name == "prepare":
            p.add_argument("--condition", required=True)
        else:
            p.add_argument("--conditions", default="sentence,chunk")
    args = parser.parse_args(argv)
    return prepare(args) if args.command == "prepare" else score(args)


if __name__ == "__main__":
    sys.exit(main())
