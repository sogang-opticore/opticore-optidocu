"""NUM5 실험 4 · 블라인드 판독 집계 — 판정이 다 모인 뒤 대응표(--key)를 열어 방식별로 센다.

    python experiments/b-retrieval/tools/citation_tally.py experiments/b-retrieval/results/citation-exp4 \\
        --key artifacts/b-retrieval/citation/exp4-key.json

- 확인 점수: 예 = 1 · 일부 = 0.5 · 아니오 = 0. 항목(대상 · 수치 · 단위 · 조건 · 출처)별 평균과, 다섯 항목이 모두 「예」인 비율
- 선호: 문항 × 판독자마다 고른 인용의 방식(동률은 따로 센다)
- 일치: 같은 문항을 본 두 판독자의 선호 일치율, 항목 판정 일치율. 선호가 갈렸거나 한 항목이라도 예 ↔ 아니오로 갈린 문항은
  세 번째 판독자 검토 목록으로 낸다
- 일관성 점검: 세 인용이 똑같은 문항에서 같은 판독자가 세 인용에 같은 판정을 냈는지
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

JUDGE = ("대상", "수치", "단위", "조건", "출처")
SCORE = {"예": 1.0, "일부": 0.5, "아니오": 0.0}
NAMES = {"core": "① 핵심 문장만", "pm1": "② 앞뒤 한 문장", "need": "③ 필요한 쪽만"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="sheet.md · judgments-*.csv 가 있는 폴더")
    parser.add_argument("--key", type=Path, required=True)
    args = parser.parse_args(argv)
    key = {i["no"]: i for i in json.loads(args.key.read_text(encoding="utf-8"))["items"]}

    rows = []
    for path in sorted(args.folder.glob("judgments-*.csv")):
        with path.open(encoding="utf-8-sig") as handle:
            for r in csv.reader(handle):
                if r and r[0].isdigit():
                    rows.append(r)
    judged = defaultdict(dict)                           # (문항, 판독자) → {인용: [항목 판정…] / "선호": 값}
    for r in rows:
        number, reader, letter = int(r[0]), r[1], r[2]
        if letter == "선호":
            judged[(number, reader)]["선호"] = r[-1].strip()
        else:
            judged[(number, reader)][letter] = [x.strip() for x in r[3:3 + len(JUDGE)]]
    missing = [(n, rd) for (n, rd), v in judged.items()
               if any(not all(v.get(l, [""] * 5)) for l in "ABC") or not v.get("선호")]

    text = (args.folder / "sheet.md").read_text(encoding="utf-8")
    identical = set()
    for block in re.split(r"\n---\n", text)[1:]:
        number = int(re.search(r"## 문항 (\d+)", block).group(1))
        parts = [p.strip() for p in re.split(r"### 인용 [ABC]\n", block)[1:]]
        if len(set(parts)) == 1:
            identical.add(number)

    score = defaultdict(lambda: defaultdict(list))
    all_yes, pref, pref_mode = Counter(), Counter(), defaultdict(Counter)
    for (number, reader), v in judged.items():
        mapping = key[number]["mapping"]
        for letter in "ABC":
            labels = v.get(letter)
            if not labels or not all(labels):
                continue
            method = mapping[letter]
            for name, label in zip(JUDGE, labels):
                score[method][name].append(SCORE.get(label, 0.0))
            all_yes[method] += all(label == "예" for label in labels)
        choice = v.get("선호", "")
        method = mapping.get(choice, "동률") if choice in "ABC" and choice else ("동률" if choice else "")
        if method:
            pref[method] += 1
            pref_mode[key[number]["mode"]][method] += 1

    agree_pref, agree_items, review = [], [], []
    for number, item in key.items():
        a, b = item["readers"]
        va, vb = judged.get((number, a)), judged.get((number, b))
        if not va or not vb:
            continue
        agree_pref.append(va.get("선호") == vb.get("선호"))
        split = False
        for letter in "ABC":
            for x, y in zip(va.get(letter, []), vb.get(letter, [])):
                agree_items.append(x == y)
                split |= {x, y} == {"예", "아니오"}
        if va.get("선호") != vb.get("선호") or split:
            review.append(number)

    lines = ["# 실험 4 · 블라인드 판독 집계\n", f"- 판정 {len(judged)}건(문항 × 판독자) · 빈칸 있는 판정 {len(missing)}건\n",
             "| 방식 | " + " | ".join(f"{j} 확인" for j in JUDGE) + " | 다섯 항목 모두 예 | 선호 |",
             "|---|" + "---|" * (len(JUDGE) + 2)]
    total_pref = sum(pref.values()) or 1
    for method in ("core", "pm1", "need"):
        cells = [f"{sum(score[method][j]) / max(1, len(score[method][j])):.0%}" for j in JUDGE]
        count = len(score[method][JUDGE[0]])
        lines.append(f"| {NAMES[method]} | " + " | ".join(cells) +
                     f" | {all_yes[method]}/{count} | {pref[method]}/{total_pref} ({pref[method] / total_pref:.0%}) |")
    lines.append(f"| 동률 | " + " | ".join("" for _ in JUDGE) + f" | | {pref['동률']}/{total_pref} |")
    lines.append("\n**유형별 선호** — " + " · ".join(
        f"{m}: " + ", ".join(f"{NAMES.get(k, k)} {v}" for k, v in pref_mode[m].most_common()) for m in ("history", "current", "mixed")))
    if agree_pref:
        lines.append(f"\n- 두 판독자 선호 일치 {sum(agree_pref)}/{len(agree_pref)} · 항목 판정 일치 "
                     f"{sum(agree_items)}/{len(agree_items)} ({sum(agree_items) / max(1, len(agree_items)):.0%})")
    lines.append(f"- 세 번째 판독자 검토(선호가 갈렸거나 예 ↔ 아니오로 갈림): {', '.join(map(str, review)) or '없음'}")
    consistent = [(n, rd) for (n, rd), v in judged.items() if n in identical
                  and len({tuple(v.get(l, [])) for l in "ABC"}) == 1]
    checked = [(n, rd) for (n, rd) in judged if n in identical]
    lines.append(f"- 일관성 점검(세 인용이 같은 문항 {sorted(identical)}): 같은 판정 {len(consistent)}/{len(checked)}")
    if missing:
        lines.append(f"- 빈칸: {missing}")
    (args.folder / "tally.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
