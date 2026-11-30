"""NUM5 실험 4 · 화면 인용 범위 — 같은 강조 문장에 표시 범위 세 가지를 1,920자 예산 안에서 적용하고 자동 채점한다.

    export OPTIDOCU_E5_DIR=$PWD/artifacts/models/multilingual-e5-small
    python experiments/b-retrieval/tools/citation_scope.py artifacts/b-retrieval/citation/baseline-v1 --name v1 \\
        --selector fusion --mixed 14
    python experiments/b-retrieval/tools/citation_scope.py artifacts/b-retrieval/citation/baseline-v2 --name v2 \\
        --selector rerank12 --mixed 10 --rerank-seeded-only

강조 문장(core)은 세 방식이 같다 — citation_units 와 같은 선택기 · 자리 나누기(단일 8, 혼합 --mixed)로 고른 문장.
- core: 강조 문장만
- pm1: 같은 조각(문단 · 목록 항목)의 앞뒤 한 문장, 표 행이면 같은 표의 위아래 행(② 후보에 있는 행)
- need: 필요한 쪽만 — 뒤 문장에 조건 · 부정 · 예외 표현이 있으면 뒤로, 강조 문장이 지시어로 시작하거나 대상(번호)이나 단위가
  빠졌는데 앞 문장에 있으면 앞으로. 표 행은 행(과 열 이름이 행 글에 다 있으면 머리행)만
표 행은 세 방식 모두 citation_hits 의 원문 좌표 규칙(행 줄 + 열 이름이 행 글에 다 있으면 머리행 줄)을 그대로 쓴다.

예산(질문당 원문 1,920자 = 제품 8 × 240): 강조 문장을 먼저 순위 차례로 넣고(출처가 둘이면 순위를 번갈아), 남은 예산에
강조 순위 차례로 그 문장의 문맥을 넣는다. 들어가지 않는 단위는 자르지 않고 뺀다. 같은 원문 구간은 한 번만 센다.
문맥은 모두 ② 후보 조각 안에서 가져온다(후보 밖에서 새로 가져온 근거 0).

출력(<폴더>/scope-<이름>.jsonl · scope-<이름>.md): 문항마다 방식별 강조 · 추가 구간과 각 추가 단위가 붙은 강조 문장,
자동 채점(완전 회수 · 강조만으로 찾은 사실 / 문맥으로 더 찾은 사실 · 글자 · 정답 근거 비율). 정답은 채점에만 쓴다.
"""
from __future__ import annotations

import argparse
import bisect
import json
import re
import statistics
import sys
from datetime import datetime
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(TOOLS))

import citation_units as U  # noqa: E402
import product_hits as PH  # noqa: E402
import score as SC  # noqa: E402
from citation_hits import merge_whitespace  # noqa: E402
from optidocu.a_pipeline.retrieval import identifiers, local_embedder, terms  # noqa: E402
from optidocu.b_pipeline.interpret import interpret  # noqa: E402
from optidocu.b_pipeline.vectors import VectorCache  # noqa: E402

METHODS = ("core", "pm1", "need")
BUDGET = 1920
# 결과를 보기 전에 정한 규칙(실행안 실험 4의 정의: 뒤에 조건 · 예외 · 부정, 앞에 대상 · 단위)
CONDITION = re.compile(r"아니|않|없|제외|별도|단[,\s]|다만|확약|희망|전망|예정|미정|조건|전제|보류|이내|이상|이하|초과|미만|한정|경우|불가|금지")
ANAPHORA = re.compile(r"^(?:이는|이|그|해당|위|상기|동|본|이때|이 경우|그 경우)[\s,]")
UNIT = re.compile(r"\d\s*(?:mm|μm|um|cm|m|kg|g|개|상자|박스|로트|장|회|일|주|개월|시간|분|원|%|EA|ea|pcs)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--name", required=True, help="결과 이름(v1 · v2 …)")
    parser.add_argument("--selector", default="fusion")
    parser.add_argument("--single", type=int, default=8)
    parser.add_argument("--mixed", type=int, default=10)
    parser.add_argument("--budget", type=int, default=BUDGET)
    parser.add_argument("--rerank-seeded-only", action="store_true", help="후보 기록의 교차 인코더 점수만(--rerank-pool 실행용)")
    parser.add_argument("--split", default="dev")
    parser.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
    parser.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq")
    parser.add_argument("--work", type=Path, default=REPO / "artifacts/b-retrieval/work")
    args = parser.parse_args(argv)

    directory = args.data_root / args.split
    catalog = json.loads((directory / "corpus.json").read_text(encoding="utf-8"))
    questions = {q["id"]: q for q in SC.read_lines(directory / "questions.jsonl")}
    gold = {g["id"]: g for g in SC.read_lines(directory / "gold.jsonl")}
    candidates = {r["id"]: r for r in SC.read_lines(args.folder / "candidates.jsonl")}
    e5 = local_embedder()
    vectors = VectorCache(args.work / "sentence-vectors.sqlite3", e5)
    raw: dict[str, str] = {}
    starts: dict[str, list[int]] = {}

    def text_of(path: str) -> str:
        if path not in raw:
            raw[path] = (args.dataset_root / path).read_text(encoding="utf-8")
        return raw[path]

    def line_of(path: str, offset: int) -> int:
        if path not in starts:
            starts[path] = [a for a, _ in PH.line_table(text_of(path))]
        return bisect.bisect_right(starts[path], offset) - 1

    def is_row(r: dict) -> bool:
        return bool(r["spans"]) and text_of(r["spans"][-1][0])[r["spans"][-1][1]:].lstrip().startswith("|")

    def merged(rows: list[dict]) -> list[dict]:
        hits = [{"path": p, "sha256": catalog["files"][p]["sha256"], "start": a, "end": b}
                for r in rows for p, a, b in r["spans"]]
        for h in hits:
            text_of(h["path"])
        return merge_whitespace(hits, raw)

    def size(rows: list[dict]) -> int:
        return sum(h["end"] - h["start"] for h in merged(rows))

    evidence_spans = {}
    for qid, g in gold.items():
        spans = {}
        for e in g["evidence"].values():
            for a, b in [(p["start"], p["end"]) for p in e.get("required_spans", [])] or [(e["start"], e["end"])]:
                spans.setdefault(e["path"], []).append((a, b))
        evidence_spans[qid] = spans

    def on_evidence(qid: str, hits: list[dict]) -> int:
        total = 0
        for h in hits:
            covered = []
            for a, b in sorted(evidence_spans[qid].get(h["path"], [])):
                a, b = max(a, h["start"]), min(b, h["end"])
                if a < b:
                    if covered and a <= covered[-1][1]:
                        covered[-1] = (covered[-1][0], max(covered[-1][1], b))
                    else:
                        covered.append((a, b))
            total += sum(b - a for a, b in covered)
        return total

    records, totals = [], {m: {"done": 0, "by_mode": {}, "chars": [], "core_chars": [], "added_chars": [], "rows": [],
                               "over": 0, "on": 0, "facts_core": 0, "facts_added": 0, "newly": 0} for m in METHODS}
    for qid, question in questions.items():
        row = candidates[qid]
        moment = datetime.fromisoformat(question["as_of"])
        reading = interpret(question["question"], now=moment, as_of=moment, scope=PH.SCOPE[question["mode"]])
        units = {src: U.units_of(rows, "sentence") for src, rows in row["sources"].items()}
        for src, us in units.items():
            # 출처별 분해 질문이 있으면(citation_hits --mixed-queries decompose) 그 출처의 질문으로 매긴다
            q_text, q_codes = reading.question, row["codes"]
            if row.get("queries", {}).get(src):
                q_text, q_codes = row["queries"][src]["question"], row["queries"][src]["codes"]
            query = {t for t in terms(q_text) if len(t) > 2}
            lowered = [c.casefold() for c in q_codes]
            q_vec, = e5.encode([q_text], query=True)
            vecs = vectors.encode([u["text"] for u in us])[0]
            for u, v in zip(us, vecs):
                u["overlap"] = len(query & set(terms(u["text"])))
                u["code"] = sum(1 for c in lowered if c in u["text"].casefold())
                u["lex"] = u["overlap"] + 2 * u["code"]
                u["sim"] = sum(a * b for a, b in zip(v, q_vec))
                rr = u["members"][0]["rr"]
                u["rr"] = rr if rr is not None else (float("-inf") if args.rerank_seeded_only else 0.0)
        chosen = U.allocate(args.selector, question["mode"], units, row["loose"], args.single, mixed_k=args.mixed)
        # 강조 순위: 출처마다 고른 차례, 출처가 둘이면 번갈아(현재 먼저)
        by_src = {}
        for src, unit in chosen:
            by_src.setdefault(src, []).append(unit["members"][0])
        order = []
        for i in range(max((len(v) for v in by_src.values()), default=0)):
            for src in ("current", "history"):
                if i < len(by_src.get(src, [])):
                    order.append((src, by_src[src][i]))
        pieces = {src: {} for src in row["sources"]}
        for src, rows in row["sources"].items():
            for r in sorted(rows, key=lambda r: (r["p"], r["s"])):
                pieces[src].setdefault(r["p"], []).append(r)
        table_rows = {}
        for src, rows in row["sources"].items():
            for r in rows:
                if is_row(r):
                    table_rows[(src, r["spans"][-1][0], line_of(r["spans"][-1][0], r["spans"][-1][1]))] = r

        def neighbours(src: str, core: dict, method: str) -> list[dict]:
            piece = pieces[src][core["p"]]
            i = piece.index(core)
            prev = piece[i - 1] if i > 0 else None
            nxt = piece[i + 1] if i + 1 < len(piece) else None
            out = []
            if method == "pm1":
                out += [x for x in (prev, nxt) if x is not None]
                if is_row(core):
                    path, a, _ = core["spans"][-1]
                    n = line_of(path, a)
                    out += [table_rows[(src, path, m)] for m in (n - 1, n + 1) if (src, path, m) in table_rows]
            elif method == "need" and not is_row(core):
                if nxt is not None and CONDITION.search(nxt["text"]):
                    out.append(nxt)
                if prev is not None and (ANAPHORA.match(core["text"])
                                         or (not identifiers(core["text"]) and identifiers(prev["text"]))
                                         or (re.search(r"\d", core["text"]) and not UNIT.search(core["text"])
                                             and UNIT.search(prev["text"]))):
                    out.append(prev)
            return out

        record = {"id": qid, "mode": question["mode"], "methods": {}}
        g = gold[qid]
        core_rows, core_keys = [], []
        for src, core in order:                          # 강조 문장 먼저(예산 안에서)
            if size(core_rows + [core]) <= args.budget:
                core_rows.append(core)
                core_keys.append((src, core["p"], core["s"]))
        core_hits = merged(core_rows)
        core_result = SC.evaluate(g, core_hits)
        for method in METHODS:
            rows, added = list(core_rows), []
            keys = set(core_keys)
            if method != "core":
                for (src, core) in [(s, c) for s, c in order if (s, c["p"], c["s"]) in set(core_keys)]:
                    for extra in neighbours(src, core, method):
                        key = (src, extra["p"], extra["s"])
                        if key in keys or size(rows + [extra]) > args.budget:
                            continue
                        rows.append(extra)
                        keys.add(key)
                        added.append({"for": [src, core["p"], core["s"]], "unit": [src, extra["p"], extra["s"]],
                                      "spans": extra["spans"]})
            hits = merged(rows)
            result = SC.evaluate(g, hits)
            total = sum(h["end"] - h["start"] for h in hits)
            core_size = sum(h["end"] - h["start"] for h in core_hits)
            t = totals[method]
            t["done"] += result["complete"]
            t["by_mode"][question["mode"]] = t["by_mode"].get(question["mode"], 0) + result["complete"]
            t["chars"].append(total)
            t["core_chars"].append(core_size)
            t["added_chars"].append(total - core_size)
            t["rows"].append(len(rows))
            t["over"] += total > args.budget
            t["on"] += on_evidence(qid, hits)
            found_core = {f["id"] for f in core_result["facts"] if f["found"]}
            found_all = {f["id"] for f in result["facts"] if f["found"]}
            t["facts_core"] += len(found_core)
            t["facts_added"] += len(found_all - found_core)
            t["newly"] += result["complete"] and not core_result["complete"]
            record["methods"][method] = {
                "complete": result["complete"], "chars": total,
                "core": [{"unit": [s, c["p"], c["s"]], "spans": c["spans"], "text": c["text"]}
                         for (s, c) in order if (s, c["p"], c["s"]) in set(core_keys)],
                "added": added}
        records.append(record)

    def summary(values):
        ordered = sorted(values)
        return {"median": statistics.median(ordered), "p95": ordered[max(0, int(len(ordered) * 0.95) - 1)], "max": ordered[-1]}

    facts_total = sum(len(g["required_evidence"]["all_of"]) for g in gold.values())
    lines = [f"# 실험 4 자동 채점 · {args.name} ({args.folder.name} · {args.selector} · 단일 {args.single} · 혼합 {args.mixed} · "
             f"예산 {args.budget:,}자)\n",
             "| 방식 | 완전 회수 | 과거 | 현재 | 혼합 | 문맥 덕에 새로 완전 | 강조로 찾은 사실 | 문맥으로 더 찾은 사실 | "
             "넘긴 글자 중앙 / p95 / 최대 | 추가 글자 중앙 / 최대 | 넘긴 단위 중앙 / 최대 | 예산 초과 | 정답 근거 비율 |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    names = {"core": "① 핵심 문장만", "pm1": "② 앞뒤 한 문장(표: 위아래 행)", "need": "③ 필요한 쪽만"}
    for method in METHODS:
        t = totals[method]
        c, a, n = summary(t["chars"]), summary(t["added_chars"]), summary(t["rows"])
        lines.append(f"| {names[method]} | {t['done']} ({t['done'] / 1.5:.1f}%) | {t['by_mode'].get('history', 0)} | "
                     f"{t['by_mode'].get('current', 0)} | {t['by_mode'].get('mixed', 0)} | {t['newly']} | "
                     f"{t['facts_core']}/{facts_total} | {t['facts_added']} | {c['median']:,.0f} / {c['p95']:,} / {c['max']:,} | "
                     f"{a['median']:,.0f} / {a['max']:,} | {n['median']:.0f} / {n['max']} | {t['over']} | "
                     f"{t['on'] / max(1, sum(t['chars'])):.0%} |")
    check = next((r for r in records if r["id"] == "B-DEV-MIXED-019"), None)
    if check:
        def shown(method):
            spans = [s for c in check["methods"][method]["core"] for s in c["spans"]] + \
                    [s for x in check["methods"][method]["added"] for s in x["spans"]]
            return any("발주확약 아님" in text_of(p)[a:b] for p, a, b in spans)
        lines.append("\n- `B-DEV-MIXED-019` 「연간량은 발주확약 아님」 표시: " +
                     " · ".join(f"{names[m]} {'예' if shown(m) else '아니오'}" for m in METHODS))
    lines.append("- 문맥은 모두 ② 후보 조각 안에서 가져왔다(후보 밖에서 새로 가져온 근거 0).")
    (args.folder / f"scope-{args.name}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
                                                          encoding="utf-8")
    (args.folder / f"scope-{args.name}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
