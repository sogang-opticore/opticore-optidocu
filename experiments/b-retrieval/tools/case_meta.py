"""사례 번호 없는 질문 · 과거 사례 메타데이터 문서와 정렬 (NUM5 기록 #30 · #39).

    python experiments/b-retrieval/tools/case_meta.py --out artifacts/b-retrieval/exp7/route \\
        --questions datasets/…/dev/questions.jsonl artifacts/b-retrieval/exp6/6-3/stress-data/dev/questions.jsonl

1) 메타데이터 문서 — 개발 시나리오(D01 …)마다 그 목록에 보이는 과거 문서만으로 사례별 메타데이터를 만든다.
   요청번호 · 대상 품번(판) · 문서 제목 · 본문에 나온 품번(판) · 수량(「1,502개」) · 문서 날짜의 달. 사람이 읽도록
   `meta/<시나리오>/<사례>.md` 로도 쓴다.
2) 정렬 — 질문에서 사례를 묘사한 단서(품번 · 판 · 수량 · 달 · 「… 건」 앞 낱말)를 뽑아 사례마다 점수를 매겨 정렬한다.
   1위 점수가 문턱 이상이고 2위와 벌어지면 그 사례를 고른다. 아니면 고르지 않는다(사례 우선을 걸지 않음).
3) 채점 — 정답 근거가 든 과거 사례와 견준다(과거 근거가 없는 문항은 「고르지 않음」이 맞음). 정답(gold)은 채점에만 쓴다.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "src"))

from optidocu.a_pipeline.retrieval import identifiers  # noqa: E402
from optidocu.b_pipeline.interpret import content_terms  # noqa: E402
from optidocu.ingestion.header import parse_header  # noqa: E402

ID = re.compile(r"REQ-[A-Z]+-\d{4}-\d{4}|(?<![A-Za-z0-9])H\d{2}(?![A-Za-z0-9])")
MONTH = re.compile(r"(?<!\d)(1[0-2]|[1-9])\s*월")
DATE = re.compile(r"(?<!\d)20\d{2}-(\d{2})-\d{2}")
QUANTITY = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{3,})\s*개")
GROUPED = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")
# 사례를 부르는 「… 건」 — 「조건」 「물건」의 건이 아니라 띄어 쓴 건. 앞의 낱말 몇 개만 사례 이름으로 본다
CASE_PHRASE = re.compile(r"((?:[^\s?!;]+\s+){1,6}?)건(?=에서는|에서|의|은|는|을|를|과|와|이|도|\s|$)")
PART = re.compile(r"(?<![A-Za-z0-9-])([A-Z]{1,3}-[A-Z]{2}\d{3})(?:\s*/?\s*([A-Z]\d?)(?:판)?)?(?![A-Za-z0-9])")


def parts(text: str) -> set[tuple[str, str]]:
    """품번과 판 — 「C-HB110 B판」 → (C-HB110, B), 「B-EM210 P0」 → (B-EM210, P0), 판이 없으면 ''."""
    return {(m.group(1), m.group(2) or "") for m in PART.finditer(text)}


def quantities(text: str) -> set[str]:
    return {q.replace(",", "") for q in QUANTITY.findall(text)}


def build(paths: list[str], root: Path) -> dict[str, dict]:
    meta: dict[str, dict] = {}
    for path in paths:
        bits = Path(path).parts
        if bits[0] != "histories" or len(bits) < 3:
            continue
        case = bits[1]
        text = (root / path).read_text(encoding="utf-8-sig")
        lines = text.splitlines()
        header = parse_header(lines)
        fields = header.fields
        title = lines[0].lstrip("# ").strip() if lines else ""
        m = meta.setdefault(case, {"case": case, "documents": [], "requests": Counter(), "targets": Counter(),
                                   "parts": Counter(), "quantities": Counter(), "months": Counter(), "terms": Counter()})
        m["documents"].append({"path": path, "title": title})
        for key, value in fields.items():
            if "요청번호" in key:
                m["requests"].update(re.findall(r"REQ-[A-Z]+-\d{4}-\d{4}", value))
            if "대상" in key:
                m["targets"][value.strip()] += 1
                m["parts"].update(parts(value))
            if any(k in key for k in ("작성", "발행", "열람", "발송")):
                m["months"].update(int(mm) for mm in DATE.findall(value))
        # 머리말이 표인 문서(「| 작성·발행 | 2025-03-05 |」) — 문서 앞부분의 날짜로 달을 읽는다
        head_months = [int(mm) for mm in DATE.findall("\n".join(lines[:20]))]
        if head_months and not any(any(k in key for k in ("작성", "발행", "열람")) for key in fields):
            m["months"].update(head_months)
        if head_months:
            m.setdefault("first", min(head_months))
            m["first"] = min(m["first"], min(head_months))
        m["parts"].update(parts(text))
        m["quantities"].update(quantities(text) | {g.replace(",", "") for g in GROUPED.findall(text)})
        m["terms"].update(set(content_terms(title + "\n" + text)))
    return meta


def write_document(m: dict, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    top = lambda counter, n=8: ", ".join(f"{k}({v})" for k, v in counter.most_common(n)) or "—"  # noqa: E731
    lines = [f"# 과거 사례 {m['case']} — 메타데이터", "",
             f"- 요청번호: {top(m['requests'], 3)}",
             f"- 대상: {top(m['targets'], 3)}",
             f"- 품번 · 판: {', '.join(f'{p} {r}'.strip() + f'({n})' for (p, r), n in m['parts'].most_common(8)) or '—'}",
             f"- 수량: {top(m['quantities'])}",
             f"- 문서 날짜의 달: {', '.join(f'{k}월({v})' for k, v in sorted(m['months'].items())) or '—'}",
             "", "| 문서 | 제목 |", "|---|---|", *[f"| {d['path']} | {d['title']} |" for d in m["documents"]], ""]
    out.write_text("\n".join(lines), encoding="utf-8")


def cues(question: str, mode: str) -> dict:
    phrases = CASE_PHRASE.findall(question)
    phrase = " ".join(p.strip() for p in phrases)
    # 혼합 질문은 「이번 …」(현재 RFQ)과 과거 사례가 섞인다 — 과거 사례를 부른 「… 건」 구절 안의 단서만 쓴다
    source = phrase if (phrase or mode == "mixed") else question
    return {"parts": parts(source), "quantities": quantities(source),
            "months": {int(m) for m in MONTH.findall(source)},
            "terms": set(content_terms(phrase)) - {t for p, _ in parts(phrase) for t in content_terms(p)},
            "phrase": phrase}


def score(c: dict, metas: dict[str, dict]) -> list[tuple[float, str, dict]]:
    df = Counter(t for m in metas.values() for t in m["terms"])
    n = max(1, len(metas))
    ranked = []
    for case, m in metas.items():
        detail = {}
        names = {p for p, _ in m["parts"]}
        part_hit = {p for p, _ in c["parts"] if p in names}
        rev_hit = {(p, r) for p, r in c["parts"] if r and (p, r) in m["parts"]}
        detail["part"] = 3 * len(part_hit) + 2 * len(rev_hit)
        detail["quantity"] = 3 * len(c["quantities"] & set(m["quantities"]))
        detail["month"] = 2 if m.get("first") in c["months"] else (1 if c["months"] & set(m["months"]) else 0)
        detail["topic"] = round(sum(math.log((n + 1) / (df[t] + 0.5)) for t in c["terms"] if t in m["terms"]), 2)
        ranked.append((sum(detail.values()), case, detail))
    return sorted(ranked, key=lambda r: (-r[0], r[1]))


def choose(ranked, threshold: float, margin: float) -> str | None:
    if not ranked or ranked[0][0] < threshold:
        return None
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < margin:
        return None
    return ranked[0][1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--questions", type=Path, nargs="+", required=True)
    parser.add_argument("--data", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev")
    parser.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq")
    parser.add_argument("--threshold", type=float, default=3.0)
    parser.add_argument("--margin", type=float, default=2.0)
    args = parser.parse_args(argv)
    catalog = json.loads((args.data / "corpus.json").read_text(encoding="utf-8"))
    gold = {g["id"]: g for g in map(json.loads, (args.data / "gold.jsonl").read_text(encoding="utf-8").splitlines()) if g}
    metas = {}
    for scenario, entry in catalog["cases"].items():
        metas[scenario] = build(entry["history"], args.dataset_root)
        for case, m in metas[scenario].items():
            write_document(m, args.out / "meta" / scenario / f"{case}.md")
    report, rows = [], []
    for qpath in args.questions:
        questions = [json.loads(line) for line in qpath.read_text(encoding="utf-8").splitlines() if line.strip()]
        tally = Counter()
        for q in questions:
            if q["mode"] == "current" or ID.search(q["question"]):
                continue                                       # 번호가 있는 질문은 제품의 사례 지목이 맡는다
            want = {e["path"].split("/")[1] for e in gold[q["id"]]["evidence"].values() if e["path"].startswith("histories/")}
            c = cues(q["question"], q["mode"])
            ranked = score(c, metas[q["case"]])
            picked = choose(ranked, args.threshold, args.margin)
            verdict = ("맞게 고름" if picked in want else "틀리게 고름") if picked else (
                "고르지 않음(근거가 사례)" if want else "고르지 않음(맞음)")
            tally[verdict] += 1
            rows.append({"file": qpath.parent.parent.name + "/" + qpath.parent.name, "id": q["id"], "question": q["question"],
                         "want": sorted(want), "picked": picked, "verdict": verdict, "phrase": c["phrase"],
                         "cues": {k: sorted(map(str, v)) if isinstance(v, set) else v for k, v in c.items()},
                         "top": [(s, case, d) for s, case, d in ranked[:3]]})
        report.append(f"| {qpath.parent.parent.name}/{qpath.parent.name} | {sum(tally.values())} | "
                      + " | ".join(str(tally[k]) for k in ("맞게 고름", "틀리게 고름", "고르지 않음(근거가 사례)", "고르지 않음(맞음)")) + " |")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "routes.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    text = "\n".join(["| 질문 세트 | 번호 없는 과거 · 혼합 | 맞게 고름 | 틀리게 고름 | 못 고름(근거가 사례) | 안 고름(맞음) |",
                      "|---|---|---|---|---|---|", *report])
    (args.out / "summary.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
