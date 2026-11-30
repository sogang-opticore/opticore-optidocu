"""인용 단위 조건 하나에서 ② → ③ 에 남는 손실을 근거마다 까닭으로 나눈다(정답을 쓰는 분석용 — 개발셋만).

    OPTIDOCU_E5_DIR=... python experiments/b-retrieval/tools/citation_leftover.py product fusion 8 pm1
    OPTIDOCU_E5_DIR=... python experiments/b-retrieval/tools/citation_leftover.py combined-v0 rerank12 8 pm1rows 10

인자: 결과 폴더 이름 · 선택기 · 자리 수 · 확장(none | pm1 | pm1rows) · 혼합 자리(생략하면 자리 수와 같음).
문장 단위만 본다(리랭커 점수는 후보 기록 것을 쓴다). pm1rows 는 citation_units 와 같이 표 행이면 같은 표의 위아래 행을 붙인다.
- 두 문장 걸친 문항(정답 근거 하나가 후보 문장 둘 이상에 걸침) 가운데 해결된 수
- 남은 근거마다: 선택에서 밀림(걸친 문장을 하나도 넘기지 못함) / 일부만 넘김, 그 문장의 출처 안 순위와 그 출처 자리 수, 인용 글
"""
import bisect, json, sys
from collections import Counter
from datetime import datetime
from pathlib import Path
sys.path.insert(0, "experiments/b-retrieval/tools"); sys.path.insert(0, "src")
import citation_units as U, score as SC, product_hits as PH
from citation_hits import merge_whitespace
from optidocu.a_pipeline.retrieval import local_embedder, terms
from optidocu.b_pipeline.interpret import interpret
from optidocu.b_pipeline.vectors import VectorCache

P, KIND, K, EXP = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
MIXED_K = int(sys.argv[5]) if len(sys.argv) > 5 else None
V = Path("datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev"); D = Path("datasets/automotive-rfq")
F = Path(f"artifacts/b-retrieval/citation/{P}")
cat = json.loads((V / "corpus.json").read_text()); gold = {g["id"]: g for g in SC.read_lines(V / "gold.jsonl")}
qs = {q["id"]: q for q in SC.read_lines(V / "questions.jsonl")}; cands = {r["id"]: r for r in SC.read_lines(F / "candidates.jsonl")}
st2 = {r["id"]: r["hits"] for r in SC.read_lines(F / "stage2.jsonl")}
e5 = local_embedder(); vc = VectorCache(Path("artifacts/b-retrieval/work/sentence-vectors.sqlite3"), e5); raw = {}
starts = {}
def R(p):
    if p not in raw: raw[p] = (D / p).read_text(encoding="utf-8")
    return raw[p]
def line_of(path, a):
    if path not in starts: starts[path] = [x for x, _ in PH.line_table(R(path))]
    return bisect.bisect_right(starts[path], a) - 1
reasons = Counter(); lines = []; spread_fixed = spread_total = 0
for qid, q in qs.items():
    g = gold[qid]; r2 = SC.evaluate(g, st2[qid])
    if not r2["complete"]: continue
    row = cands[qid]; m = datetime.fromisoformat(q["as_of"])
    rd = interpret(q["question"], now=m, as_of=m, scope=PH.SCOPE[q["mode"]])
    query = {t for t in terms(rd.question) if len(t) > 2}; low = [c.casefold() for c in row["codes"]]
    qv, = e5.encode([rd.question], query=True)
    units = {s: U.units_of(rs, "sentence") for s, rs in row["sources"].items()}
    for us in units.values():
        texts = [u["text"] for u in us]; vs = vc.encode(texts)[0]
        for u, v in zip(us, vs):
            u["overlap"] = len(query & set(terms(u["text"]))); u["code"] = sum(1 for c in low if c in u["text"].casefold())
            u["lex"] = u["overlap"] + 2 * u["code"]; u["sim"] = sum(a * b for a, b in zip(v, qv)); u["rr"] = u["members"][0]["rr"]
    chosen = U.allocate(KIND, q["mode"], units, row["loose"], K, mixed_k=MIXED_K)
    pieces = {s: {} for s in row["sources"]}
    for s, rs in row["sources"].items():
        for x in sorted(rs, key=lambda x: (x["p"], x["s"])): pieces[s].setdefault(x["p"], []).append(x)
    deliv = set(); picked = set()
    for s, u in chosen:
        pc = pieces[s][u["p"]]; i = pc.index(u["members"][0]); picked.add((s, u["p"], u["s"]))
        for j in ([i - 1, i, i + 1] if EXP in ("pm1", "pm1rows") else [i]):
            if 0 <= j < len(pc): deliv.add((s, pc[j]["p"], pc[j]["s"]))
    if EXP == "pm1rows":                                 # 표 행이면 같은 표의 위아래 행(② 후보에 있는 것)
        table = {}
        for s, rs in row["sources"].items():
            for x in rs:
                if x["spans"] and R(x["spans"][-1][0])[x["spans"][-1][1]:].lstrip().startswith("|"):
                    table[(s, x["spans"][-1][0], line_of(x["spans"][-1][0], x["spans"][-1][1]))] = x
        for s, p_, sidx in list(deliv):
            x = next(x for x in pieces[s][p_] if x["s"] == sidx)
            if not x["spans"]:
                continue
            path, a, _ = x["spans"][-1]; n = line_of(path, a)
            if (s, path, n) in table:
                for other in (n - 1, n + 1):
                    y = table.get((s, path, other))
                    if y is not None: deliv.add((s, y["p"], y["s"]))
    hits = []
    for s, p, sidx in deliv:
        x = next(x for x in pieces[s][p] if x["s"] == sidx)
        for path, a, b in x["spans"]: R(path); hits.append({"path": path, "sha256": cat["files"][path]["sha256"], "start": a, "end": b})
    r3 = SC.evaluate(g, merge_whitespace(hits, raw))
    # 두 문장 걸침 문항(정답 근거 하나가 후보 문장 둘 이상에 걸침)
    spread = False
    for f in g["required_evidence"]["all_of"]:
        for alt in f["any_of"]:
            for ref in alt["all_of"]:
                e = g["evidence"][ref]; rs = row["sources"].get(e["source"], [])
                for st, en in [(p["start"], p["end"]) for p in e.get("required_spans", [])] or [(e["start"], e["end"])]:
                    over = [x for x in rs if any(pp == e["path"] and a < en and st < b for pp, a, b in x["spans"])]
                    if len(over) >= 2 and not any(any(pp == e["path"] and a <= st and en <= b for pp, a, b in x["spans"]) for x in over): spread = True
    if spread:
        spread_total += 1; spread_fixed += r3["complete"]
    if r3["complete"]: continue
    found2 = set(r2["found_evidence"]); seats = Counter(s for s, _ in chosen)
    for f2, f3 in zip(r2["facts"], r3["facts"]):
        if not f2["found"] or f3["found"]: continue
        spec = next(f for f in g["required_evidence"]["all_of"] if f["id"] == f2["id"])
        alt = next((a["all_of"] for a in spec["any_of"] if set(a["all_of"]) <= found2), spec["any_of"][0]["all_of"])
        for ref in alt:
            e = g["evidence"][ref]; s = e["source"]; rs = row["sources"].get(s, [])
            order = [ (u["p"], u["s"]) for u in U.pick(KIND, units.get(s, []), 999, row["loose"] and s == "current")]
            for st, en in [(p["start"], p["end"]) for p in e.get("required_spans", [])] or [(e["start"], e["end"])]:
                over = [x for x in rs if any(pp == e["path"] and a < en and st < b for pp, a, b in x["spans"])]
                if SC.covered(st, en, sorted((a, b) for h in merge_whitespace(hits, raw) for pp, a, b in [(h["path"], h["start"], h["end"])] if pp == e["path"])): continue
                if not over: why = "후보에 없음"
                else:
                    keys = [(x["p"], x["s"]) for x in over]
                    inside = [k for k in keys if (s, *k) in deliv]
                    ranks = sorted(order.index(k) + 1 for k in keys if k in order)
                    pos = sorted({(x["p"], pieces[s][x["p"]].index(x)) for x in over})
                    contiguous = len({p for p, _ in pos}) == 1 and pos[-1][1] - pos[0][1] == len(pos) - 1
                    if inside: why = f"일부만 넘김(걸친 문장 {len(over)} · 넘긴 {len(inside)})" + ("" if contiguous else " · 떨어진 문장/다른 조각")
                    else: why = "선택에서 밀림"
                    why += f" | 순위 {ranks[:3]} · 그 출처 자리 {seats.get(s,0)}"
                reasons[why.split(" |")[0].split("(")[0]] += 1
                lines.append(f"{qid} {f2['id']} [{s}] {why} | {e.get('quote', '')[:70]!r}")
print(f"## {P} · {KIND} · 자리 {K} (혼합 {MIXED_K or K}) · {EXP}\n- 두 문장 걸친 문항 {spread_total} 중 해결 {spread_fixed}\n- 남은 근거 까닭: {dict(reasons)}")
print("\n".join(lines))
