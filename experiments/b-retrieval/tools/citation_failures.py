"""실패 문항 진단 — 답이 틀린 문항마다 처음 실패한 단계와 까닭을 적는다(진단 전용, 설정을 바꾸지 않는다).

    python experiments/b-retrieval/tools/citation_failures.py artifacts/b-retrieval/exp6/6-5 --split validation \\
        --name v2 --folder final --scope v2m14 --method pm1

단계(처음 실패한 곳)
1. ① 검색: 검색 상위 조각에 필수 근거가 다 없다 — 과거 쪽 / 현재 쪽
2. ② 필터: 검색에는 있었는데 관련성 필터 · 후보 복구 뒤에 빠졌다
3. ③ 문장 선택: 필터 뒤 조각에는 있는데 모델 입력 문장(강조 + 앞뒤 · 표 이웃 행, 1,920자)에 다 들지 않았다
   — 빠진 근거가 후보 문장에 있었는지, 표 행인지
4. ④ 답 생성: 모델 입력에 근거가 다 있는데 답이 틀리거나 빠졌다
   — 답 없음(수치 대조가 모두 버림) · 일부를 수치 대조가 버림 · 사실 틀림 · 사실 빠뜨림, 채점 사유와 수치 · 조건 · 출처 표시
검증셋을 보고 설정을 고치면 「검증을 참고한 탐색 결과」로 따로 적는다.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path.insert(0, str(TOOLS))

import score as SC  # noqa: E402
from citation_hits import merge_whitespace  # noqa: E402
from citation_mixed import sides  # noqa: E402

NAMED = re.compile(r"(?<![A-Za-z0-9])(?:H\d{2}|REQ-[A-Z]+-\d{4}-\d{4})(?![A-Za-z0-9])", re.I)
SIDE = {"history": "과거", "current": "현재"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path)
    parser.add_argument("--split", default="validation")
    parser.add_argument("--name", default="v2")
    parser.add_argument("--folder", default="final")
    parser.add_argument("--scope", default="v2m14")
    parser.add_argument("--method", default="pm1")
    parser.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
    parser.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq")
    args = parser.parse_args(argv)
    directory = args.data_root / args.split
    gold = {g["id"]: g for g in SC.read_lines(directory / "gold.jsonl")}
    questions = {q["id"]: q for q in SC.read_lines(directory / "questions.jsonl")}
    catalog = json.loads((directory / "corpus.json").read_text(encoding="utf-8"))
    folder = args.out / args.folder
    stage1 = {r["id"]: r["hits"] for r in SC.read_lines(folder / "stage1.jsonl")}
    stage2 = {r["id"]: r["hits"] for r in SC.read_lines(folder / "stage2.jsonl")}
    scope = {r["id"]: r for r in SC.read_lines(folder / f"scope-{args.scope}.jsonl")}
    candidates = {r["id"]: r for r in SC.read_lines(folder / "candidates.jsonl")}
    answers = {a["id"]: a for a in SC.read_lines(args.out / f"answers-{args.name}.jsonl")}
    judged = {j["key"].split(":", 1)[1]: j for j in SC.read_lines(args.out / f"judge-{args.name}.jsonl")}
    raw: dict[str, str] = {}

    def text_of(path):
        if path not in raw:
            raw[path] = (args.dataset_root / path).read_text(encoding="utf-8")
        return raw[path]

    def delivered(qid):
        m = scope[qid]["methods"][args.method]
        spans = [s for c in m["core"] for s in c["spans"]] + [s for x in m["added"] for s in x["spans"]]
        hits = [{"path": p, "sha256": catalog["files"][p]["sha256"], "start": a, "end": b} for p, a, b in spans]
        for h in hits:
            text_of(h["path"])
        return merge_whitespace(hits, raw)

    def targets(e):
        return [(p["start"], p["end"]) for p in e.get("required_spans", [])] or [(e["start"], e["end"])]

    rows, stages, causes = [], Counter(), Counter()
    for qid, g in gold.items():
        a = answers[qid]
        j = judged.get(qid) if a["answer"].strip() else None
        if j and all(f["verdict"] == "맞음" for f in j["result"]["facts"]):
            continue
        row = {"id": qid, "rfq": g["case"], "mode": g["mode"], "named": bool(NAMED.search(questions[qid]["question"])),
               "question": questions[qid]["question"], "expected": g["expected_answer"], "answer": a["answer"]}
        h1, c1 = sides(g, stage1[qid])
        h2, c2 = sides(g, stage2[qid])
        hits3 = delivered(qid)
        h3, c3 = sides(g, hits3)
        need = {"history": g["mode"] != "current", "current": g["mode"] != "history"}
        missing = lambda h, c: [SIDE[s] for s, ok in (("history", h), ("current", c)) if need[s] and not ok]
        if not SC.evaluate(g, stage1[qid])["complete"]:
            row["stage"], row["detail"] = "① 검색", "빠진 쪽: " + " · ".join(missing(h1, c1) or ["(사실 일부)"])
        elif not SC.evaluate(g, stage2[qid])["complete"]:
            row["stage"], row["detail"] = "② 필터", "빠진 쪽: " + " · ".join(missing(h2, c2) or ["(사실 일부)"])
        elif not SC.evaluate(g, hits3)["complete"]:
            notes = []
            for e in g["evidence"].values():
                spans = [(h["path"], h["start"], h["end"]) for h in hits3]
                if any(SC.covered(s, t, sorted((a_, b_) for p_, a_, b_ in spans if p_ == e["path"])) for s, t in targets(e)):
                    continue
                rows_ = candidates[qid]["sources"].get(e["source"], [])
                over = [r for r in rows_ if any(p == e["path"] and a_ < t and s < b_ for p, a_, b_ in r["spans"]
                                                for s, t in targets(e))]
                line_start = text_of(e["path"]).rfind("\n", 0, e["start"]) + 1
                table = text_of(e["path"])[line_start:].lstrip().startswith("|")
                notes.append(f"{SIDE[e['source']]} 근거 {'후보에 있음' if over else '후보에 없음'}{' · 표 행' if table else ''}")
            row["stage"], row["detail"] = "③ 문장 선택", " / ".join(dict.fromkeys(notes)) or "(사실 일부)"
        else:
            row["stage"] = "④ 답 생성"
            if not a["answer"].strip():
                cause = "답 없음(수치 대조가 모두 버림)" if a.get("dropped") else "답 없음(모델이 비움)"
            elif a.get("dropped"):
                cause = "일부를 수치 대조가 버림"
            elif any(f["verdict"] == "틀림" for f in j["result"]["facts"]):
                cause = "사실 틀림"
            else:
                cause = "사실 빠뜨림"
            causes[cause] += 1
            flags = [k for k, v in (("수치 오류", "number_error"), ("조건 오류", "condition_error"), ("출처 혼동", "source_mixup"))
                     if j and j["result"].get(v)]
            reasons = [f"{f['id']} {f['verdict']}: {f['reason']}" for f in (j["result"]["facts"] if j else [])
                       if f["verdict"] != "맞음"]
            row["detail"] = cause + (f" · {', '.join(flags)}" if flags else "")
            row["judge"] = reasons
        stages[row["stage"]] += 1
        rows.append(row)

    by_mode = Counter((r["stage"], r["mode"]) for r in rows)
    by_rfq = Counter((r["rfq"], r["stage"]) for r in rows)
    order = ["① 검색", "② 필터", "③ 문장 선택", "④ 답 생성"]
    lines = [f"# 실패 문항 진단 · {args.split} · {args.name} ({len(rows)}/{len(gold)}문항 실패)\n",
             "진단 전용이다. 이 결과로 설정을 고치면 「검증을 참고한 탐색 결과」로 따로 적는다.\n",
             "## 처음 실패한 단계\n", "| 단계 | 문항 | 과거 | 현재 | 혼합 |", "|---|---|---|---|---|"]
    for s in order:
        lines.append(f"| {s} | {stages[s]} | {by_mode[(s, 'history')]} | {by_mode[(s, 'current')]} | {by_mode[(s, 'mixed')]} |")
    lines.append("\n**④ 답 생성의 까닭** — " + " · ".join(f"{k} {v}" for k, v in causes.most_common()))
    rfqs = sorted({r["rfq"] for r in rows})
    lines += ["\n## RFQ별\n", "| RFQ | " + " | ".join(order) + " |", "|---|" + "---|" * len(order)]
    for rfq in sorted({g["case"] for g in gold.values()}):
        lines.append(f"| {rfq} | " + " | ".join(str(by_rfq[(rfq, s)]) for s in order) + " |")
    lines.append("\n## 문항별\n")
    for s in order:
        for r in [r for r in rows if r["stage"] == s]:
            lines.append(f"### {r['id']} · {r['rfq']} · {r['mode']} · {s}{' · 사례 지목' if r['named'] else ''}")
            lines.append(f"- 까닭: {r['detail']}")
            lines.append(f"- 질문: {r['question']}")
            lines.append(f"- 예상 답: {r['expected']}")
            lines.append(f"- 챗봇 답: {r['answer'].replace(chr(10), ' / ') or '(없음)'}")
            for reason in r.get("judge", []):
                lines.append(f"  - 채점: {reason}")
            lines.append("")
    report = "\n".join(lines) + "\n"
    out = args.out / f"failures-{args.split}-{args.name}.md"
    out.write_text(report, encoding="utf-8")
    (args.out / f"failures-{args.split}-{args.name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n",
                                                                       encoding="utf-8")
    print("\n".join(lines[:lines.index("## 문항별\n") if "## 문항별\n" in lines else 30]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
