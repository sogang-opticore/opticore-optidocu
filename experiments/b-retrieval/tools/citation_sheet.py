"""NUM5 실험 4 · 24문항 블라인드 판독표 — 표본을 고정 시드로 고르고, 같은 질문 · 같은 답에 세 인용을 방식명 없이 섞어 낸다.

    python experiments/b-retrieval/tools/citation_sheet.py artifacts/b-retrieval/citation/baseline-v1 --name v1 \\
        --out experiments/b-retrieval/results/citation-exp4 --key artifacts/b-retrieval/citation/exp4-key.json

- 표본(방식별 점수를 보기 전에 고정): 개발 과거 · 현재 · 혼합에서 8문항씩. ② 에서 근거를 다 찾았고 필수 사실마다 강조 문장이
  하나 이상 정답 구간에 닿은 문항 중에서 고른다(검색 · 선택 실패가 판독에 섞이지 않게). 유형마다 난이도(기초 · 표준 · 도전)를
  3 · 3 · 2로 맞추고, 전체에 표 근거 2문항 이상 · 조건 · 부정 · 예외가 답에 든 문항 2문항 이상 · 한 문장으로 충분한 대조 1문항
  이상 · `B-DEV-MIXED-019`를 넣는다. 시드 20261130.
- 화면: 모델이 정답 근거 문장을 정확히 인용했다고 가정한다 — 정답 구간과 겹치는 강조 문장과, 방식별로 그 문장에 붙은
  문맥만 보인다(scope-<이름>.jsonl). 강조 문장은 굵게, 원문 차례로, 출처 경로를 붙인다.
- 세 인용이 똑같은 문항(강조 문장에 붙일 문맥이 없는 경우)도 그대로 둔다 — 같은 인용에 같은 판정이 나오는지 보는 일관성 점검이다.
- 배정: 세 판독자가 짝 셋(1 · 2 / 2 · 3 / 3 · 1)으로 8문항씩 — 1인 16문항. 유형이 짝마다 고르게 섞이게 나눈다.
- 출력: <out>/sample.json(표본 · 고른 까닭), <out>/sheet.md(판독용 — 방식명 없음), <out>/judgments.csv(판정 양식).
  인용 기호 → 방식 대응은 --key 파일에만 둔다(판독이 끝날 때까지 공유하지 않는다).
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path.insert(0, str(TOOLS))

import score as SC  # noqa: E402
from citation_scope import CONDITION, METHODS  # noqa: E402

SEED = 20261130
LEVELS = {"기초": 3, "표준": 3, "도전": 2}
MUST = ["B-DEV-MIXED-019"]
JUDGE = ("대상", "수치", "단위", "조건", "출처")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--name", default="v1")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--readers", default="판독자1,판독자2,판독자3", help="판독자 세 이름(짝: 1 · 2 / 2 · 3 / 3 · 1)")
    parser.add_argument("--split", default="dev")
    parser.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
    parser.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq")
    args = parser.parse_args(argv)

    directory = args.data_root / args.split
    questions = {q["id"]: q for q in SC.read_lines(directory / "questions.jsonl")}
    gold = {g["id"]: g for g in SC.read_lines(directory / "gold.jsonl")}
    stage2 = {r["id"]: r["hits"] for r in SC.read_lines(args.folder / "stage2.jsonl")}
    scope = {r["id"]: r for r in SC.read_lines(args.folder / f"scope-{args.name}.jsonl")}
    raw: dict[str, str] = {}

    def text_of(path: str) -> str:
        if path not in raw:
            raw[path] = (args.dataset_root / path).read_text(encoding="utf-8")
        return raw[path]

    def targets(e: dict) -> list[tuple[int, int]]:
        return [(p["start"], p["end"]) for p in e.get("required_spans", [])] or [(e["start"], e["end"])]

    def overlaps(spans, e) -> bool:
        return any(p == e["path"] and a < end and start < b for p, a, b in spans for start, end in targets(e))

    # 표본 후보와 고른 까닭(정답 구조만 본다 — 방식별 점수는 보지 않는다)
    info = {}
    for qid, g in gold.items():
        if not SC.evaluate(g, stage2[qid])["complete"]:
            continue
        cores = scope[qid]["methods"]["core"]["core"]
        facts_ok = all(any(all(any(overlaps(c["spans"], g["evidence"][ref]) for c in cores) for ref in alt["all_of"])
                           for alt in fact["any_of"]) for fact in g["required_evidence"]["all_of"])
        if not facts_ok:
            continue
        evidence = list(g["evidence"].values())
        table = any(text_of(e["path"])[text_of(e["path"]).rfind("\n", 0, e["start"]) + 1:].lstrip().startswith("|")
                    for e in evidence)
        text = g["expected_answer"] + " ".join(f["claim"] for f in g["required_evidence"]["all_of"])
        condition = bool(CONDITION.search(text))
        span = targets(evidence[0]) if len(evidence) == 1 else []
        single = (g["structure"]["required_facts"] == 1 and len(evidence) == 1          # 강조 문장 하나에 정답 구간이 다 듦
                  and any(p == evidence[0]["path"] and a <= span[0][0] and span[-1][1] <= b
                          for c in cores for p, a, b in c["spans"]))
        info[qid] = {"mode": g["mode"], "level": g["difficulty"]["level"], "table": table, "condition": condition,
                     "single": single}

    rng = random.Random(SEED)
    chosen: list[str] = []
    for mode in ("history", "current", "mixed"):
        pool = sorted(q for q, i in info.items() if i["mode"] == mode)
        rng.shuffle(pool)
        picked = [q for q in MUST if q in pool]
        quota = dict(LEVELS)
        for q in picked:
            quota[info[q]["level"]] = quota.get(info[q]["level"], 0) - 1
        for q in pool:
            if len(picked) >= 8:
                break
            if q not in picked and quota.get(info[q]["level"], 0) > 0:
                picked.append(q)
                quota[info[q]["level"]] -= 1
        for q in pool:                                   # 난이도가 모자라면 남는 문항으로 채운다
            if len(picked) >= 8:
                break
            if q not in picked:
                picked.append(q)
        chosen += picked

    def need(flag: str, minimum: int):
        """전체에 flag 문항이 minimum 개 이상이 되도록, 같은 유형 · 같은 난이도의 다른 문항과 바꾼다."""
        while sum(info[q][flag] for q in chosen) < minimum:
            swapped = False
            for q in [q for q in chosen if not info[q][flag] and q not in MUST]:
                spare = [x for x in sorted(info) if x not in chosen and info[x][flag]
                         and info[x]["mode"] == info[q]["mode"] and info[x]["level"] == info[q]["level"]]
                if spare:
                    chosen[chosen.index(q)] = rng.choice(spare)
                    swapped = True
                    break
            if not swapped:
                break
    need("table", 2)
    need("condition", 2)
    need("single", 1)

    # 짝 배정: 유형이 고르게 섞이게 세 묶음
    by_mode = {m: [q for q in chosen if info[q]["mode"] == m] for m in ("history", "current", "mixed")}
    blocks = [[], [], []]
    for m in by_mode:
        for i, q in enumerate(by_mode[m]):
            blocks[i % 3 if len(blocks[i % 3]) < 8 else min(range(3), key=lambda b: len(blocks[b]))].append(q)
    r1, r2, r3 = [x.strip() for x in args.readers.split(",")]
    pairs = [(r1, r2), (r2, r3), (r3, r1)]
    order = [(q, pairs[b]) for b in range(3) for q in blocks[b]]

    def render(qid: str, method: str) -> list[str]:
        """정답 구간과 겹치는 강조 문장 + 그 문장에 붙은 문맥을 원문 차례로."""
        g = gold[qid]
        m = scope[qid]["methods"][method]
        cited = [c for c in m["core"] if any(overlaps(c["spans"], e) for e in g["evidence"].values())]
        keys = {tuple(c["unit"]) for c in cited}
        # 표 행은 [머리행, 행] 두 구간 — 굵게는 행만
        segments = [(p, a, b, i == len(c["spans"]) - 1) for c in cited for i, (p, a, b) in enumerate(c["spans"])]
        segments += [(p, a, b, False) for x in m["added"] if tuple(x["for"]) in keys for p, a, b in x["spans"]]
        segments.sort(key=lambda s: (s[0], s[1], not s[3]))
        out, last = [], None
        for path, a, b, core in segments:
            if last and last[0] == path and a < last[2]:          # 겹치는 구간은 한 번만
                a = last[2]
                if a >= b:
                    continue
            piece = text_of(path)[a:b].strip()
            if not piece:
                continue
            piece = "\n".join(line for line in piece.split("\n") if not re.fullmatch(r"\s*\|[\s:|-]+\|\s*", line))
            body = f"**{piece}**" if core else piece
            gap = text_of(path)[last[2]:a] if last and last[0] == path else None
            if gap is not None and all(not line.strip() or re.fullmatch(r"\s*\|[\s:|-]+\|\s*", line)
                                       for line in gap.split("\n")):
                out[-1] += (" " if "\n" not in gap else "\n") + body          # 사이가 공백 · 표 구분선뿐이면 한 덩어리
            elif gap is not None:
                out[-1] += "\n…\n" + body                                    # 같은 문서의 떨어진 구간
            else:
                out.append(f"[{path}]\n{body}")
            last = (path, a, b)
        return out

    key, sheet, rows = {"seed": SEED, "items": []}, [], []
    per_reader = {r: [] for r in (r1, r2, r3)}
    sheet.append("# 실험 4 · 화면 인용 블라인드 판독표\n")
    sheet.append("각 문항의 **질문과 답**을 읽고, 인용 A · B · C 만 보고 답의 대상 · 수치 · 단위 · 조건 · 출처를 확인할 수 있는지 판정합니다. "
                 "굵은 글씨가 강조 문장이고 나머지는 함께 보여 주는 문맥입니다. 세 인용이 같아 보이면 그대로 같다고 적습니다. "
                 "판정은 `judgments.csv`에 적습니다(예 / 일부 / 아니오, 혼동을 준 구절, 문항마다 선호 A · B · C · 동률).\n")
    for number, (qid, pair) in enumerate(order, 1):
        letters = list(METHODS)
        rng.shuffle(letters)
        mapping = dict(zip("ABC", letters))
        key["items"].append({"no": number, "id": qid, "readers": pair, "mapping": mapping, **info[qid]})
        q, g = questions[qid], gold[qid]
        start = len(sheet)
        sheet.append(f"\n---\n\n## 문항 {number} · {' · '.join(pair)}\n")
        sheet.append(f"**질문** {q['question']}\n\n**답** {g['expected_answer']}\n")
        for letter in "ABC":
            sheet.append(f"### 인용 {letter}\n")
            for block in render(qid, mapping[letter]):
                head, _, body = block.partition("\n")
                sheet.append(f"`{head.strip('[]')}`\n")
                sheet.append("\n".join("> " + line for line in body.split("\n")) + "\n")
        for reader in pair:
            per_reader[reader] += sheet[start:]
        for reader in pair:
            for letter in "ABC":
                rows.append([number, reader, letter, *[""] * len(JUDGE), "", ""])
            rows.append([number, reader, "선호", *[""] * len(JUDGE), "", ""])

    args.out.mkdir(parents=True, exist_ok=True)
    sample = {"seed": SEED, "rule": __doc__.split("- 표본")[1].split("- 화면")[0].strip(),
              "items": [{"no": i["no"], "id": i["id"], "mode": i["mode"], "level": i["level"], "readers": i["readers"],
                         "table": i["table"], "condition": i["condition"], "single": i["single"]} for i in key["items"]]}
    (args.out / "sample.json").write_text(json.dumps(sample, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (args.out / "sheet.md").write_text("\n".join(sheet) + "\n", encoding="utf-8")
    with (args.out / "judgments.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["문항", "판독자", "인용", *[f"{j} 확인(예/일부/아니오)" for j in JUDGE], "혼동을 준 구절",
                         "비고(인용=선호이면 A/B/C/동률)"])
        writer.writerows(rows)
    head = sheet[:2]
    for reader, part in per_reader.items():                 # 사람별 판독표 · 판정 양식(본인 16문항만)
        (args.out / f"sheet-{reader}.md").write_text("\n".join([head[0].rstrip() + f" · {reader}\n", head[1], *part]) + "\n",
                                                     encoding="utf-8")
        with (args.out / f"judgments-{reader}.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow(["문항", "판독자", "인용", *[f"{j} 확인(예/일부/아니오)" for j in JUDGE], "혼동을 준 구절",
                             "비고(인용=선호이면 A/B/C/동률)"])
            writer.writerows([r for r in rows if r[1] == reader])
    args.key.parent.mkdir(parents=True, exist_ok=True)
    args.key.write_text(json.dumps(key, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    counts = {f: sum(info[q][f] for q in chosen) for f in ("table", "condition", "single")}
    levels = {m: [info[q]["level"] for q in chosen if info[q]["mode"] == m] for m in ("history", "current", "mixed")}
    print(json.dumps({"eligible": len(info), "chosen": len(chosen), "flags": counts,
                      "levels": {m: {lv: v.count(lv) for lv in LEVELS} for m, v in levels.items()},
                      "blocks": [len(b) for b in blocks]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
