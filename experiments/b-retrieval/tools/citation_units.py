"""NUM5 실험 4 · 인용 단위 모의 — citation_hits.py 가 남긴 후보 문장 기록으로 문장 선택을 다시 해 본다.

    export OPTIDOCU_E5_DIR=$PWD/artifacts/models/multilingual-e5-small
    python experiments/b-retrieval/tools/citation_units.py artifacts/b-retrieval/citation/product

같은 ② 후보에서, 선택기 규칙(정렬 · 동점 처리 · 혼합 자리 나누기 · 낱말 0점일 때 첫 문장 채우기)은 citation_hits.Selector 와
같게 두고 셋을 바꾼다.
- 단위
  - sentence: 제품 후보 문장(answer._candidates) 그대로
  - merged: 문장 나누기 보정. 같은 조각에서 바로 앞 후보에 붙인다 — 30자 미만이거나, 이어짐 표지(단 · 다만 · 이 경우 · 해당 …)로
    시작하거나, 앞 문장이 ':' 로 끝날 때(한 단위 최대 3문장)
  - window: 같은 조각의 이웃한 두 후보 문장 묶음(조각에 문장이 하나면 그 문장)
  - 단위 점수는 단위 글 전체로 다시 매긴다(낱말 겹침 · 번호 · E5 유사도 · 교차 인코더). 이웃 묶음끼리 문장을 나눠 가지면
    뒤의 것은 건너뛴다.
- 자리 수: 문항당 단위 수 상한(제품 8). 혼합은 제품처럼 현재 RFQ 쪽이 절반(올림), 남는 자리는 다른 쪽
- 확장: none · pm1(고른 단위의 앞뒤 한 문장을 같은 조각에서 붙여 넘김)

'상위 3개 중 모델이 하나 고르기'도 잰다. 출처마다 상위 3단위를 넘겼을 때
- 1위만: 상위 1단위(혼합은 출처마다 1)만 넘기면 완전 회수인가
- 3개 합: 셋을 모두 넘기면 완전 회수인가
- 하나 고르기 상한: 셋 중 하나(혼합은 출처마다 하나)만으로 완전 회수가 되는 것이 있는가 — 모델이 가장 잘 골랐을 때의 상한

2차 조건(--sections round2, 기록 #11) — 문장 단위 · 단일 8자리에서
- 혼합 자리: 8(4+4, 제품) · 10(5+5)
- 확장 pm1rows: 앞뒤 한 문장 + 고른 문장이 표 행이면 같은 표의 위아래 행(② 후보에 있는 행)
- 선택기 rerank12: 결합 상위 12개만 교차 인코더로 다시 매김(지연 절반), fusion_rr: 결합 순위에 교차 인코더 순위를 하나 더 넣은 RRF(후보 전부), fusion_rr12: 결합 상위 12개만 교차 인코더로 매겨 넣음
- 넘긴 글 중 정답 근거(필수 구간) 비율과 1,920자(제품 8문장 × 240자) 초과 문항 수를 함께 낸다

3차 조건(--sections round3, 기록 #13) — 문장 단위 · 단일 8자리에서
- 혼합 자리 10 · 12 · 14
- 배분 half(제품: 현재 절반 올림) · pooled(리랭커 점수가 두 출처에서 같은 눈금이라는 점을 써서, 출처마다 3자리를 먼저 주고
  나머지는 두 출처 후보를 리랭커 점수 차례로 채움 — rerank · rerank12 만)
- 확장 pm1table: 앞뒤 한 문장 + 고른 문장이 표 행이면 그 표가 800자 이하일 때 ② 후보에 있는 그 표의 행 전부

정답은 채점에만 쓴다. 단위 규칙과 상수는 결과를 보기 전에 정했다. 개발셋 결과로 고치면 검증셋에서 다시 확인한다.
"""
from __future__ import annotations

import argparse
import bisect
import itertools
import json
import re
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(TOOLS))

import product_hits as PH  # noqa: E402
import score as SC  # noqa: E402
from citation_hits import CrossEncoder, merge_whitespace  # noqa: E402
from optidocu.a_pipeline.retrieval import local_embedder, terms  # noqa: E402
from optidocu.b_pipeline.interpret import interpret  # noqa: E402
from optidocu.b_pipeline.vectors import VectorCache  # noqa: E402

SELECTORS = ("lexical", "semantic", "fusion", "rerank")
ROUND2_SELECTORS = ("lexical", "semantic", "fusion", "rerank", "rerank12", "fusion_rr", "fusion_rr12")
BUDGET_CHARS = 1920                                      # 제품 모델 입력 상한 — 8문장 × 240자
SHORT = 30
LEADS = re.compile(r"(?:단[,\s]|단서|다만|이 ?경우|이 ?때|그 ?경우|해당 |위 |상기 |또한|그러나|하지만|즉[,\s]|※|\()")
# (단위, 자리 수, 확장) — 첫 줄이 제품과 같은 조건(검증용)
BUDGET = [("sentence", 8, "none"), ("sentence", 6, "none"), ("sentence", 5, "none"), ("sentence", 4, "none"),
          ("sentence", 8, "pm1"), ("sentence", 6, "pm1"), ("sentence", 5, "pm1"), ("sentence", 4, "pm1"),
          ("sentence", 3, "pm1"),
          ("merged", 8, "none"), ("merged", 6, "none"), ("merged", 5, "pm1"),
          ("window", 6, "none"), ("window", 5, "none"), ("window", 4, "none"), ("window", 3, "none")]
TOP3 = [("sentence", "none"), ("sentence", "pm1"), ("merged", "none"), ("window", "none"), ("window", "pm1")]
# 2차 조건 (확장, 혼합 자리) — 단일은 8자리
ROUND2 = [("none", 8), ("pm1", 8), ("pm1", 10), ("pm1rows", 8), ("pm1rows", 10)]
# 3차 조건 (확장, 혼합 자리, 배분)
ROUND3 = [("pm1rows", 10, "half"), ("pm1rows", 12, "half"), ("pm1rows", 14, "half"),
          ("pm1rows", 10, "pooled"), ("pm1rows", 12, "pooled"),
          ("pm1table", 10, "half"), ("pm1table", 12, "half"), ("pm1table", 12, "pooled")]
ROUND3_SELECTORS = ("fusion", "rerank", "rerank12")
TABLE_MAX = 800
_SEPARATOR = re.compile(r"\s*\|[\s:|-]+\|\s*")


def units_of(rows: list[dict], unit: str) -> list[dict]:
    """출처 하나의 후보 문장 기록 → 단위들(조각 차례 · 문장 차례)."""
    pieces: dict[int, list[dict]] = {}
    for row in sorted(rows, key=lambda r: (r["p"], r["s"])):
        pieces.setdefault(row["p"], []).append(row)
    out = []
    for p, piece in pieces.items():
        if unit == "sentence":
            groups = [[r] for r in piece]
        elif unit == "window":
            groups = [piece[i:i + 2] for i in range(max(1, len(piece) - 1))]
        else:
            groups = []
            for r in piece:
                if groups and len(groups[-1]) < 3 and (len(r["text"]) < SHORT or LEADS.match(r["text"])
                                                       or groups[-1][-1]["text"].endswith(":")):
                    groups[-1].append(r)
                else:
                    groups.append([r])
        out += [{"p": p, "s": g[0]["s"], "members": g, "text": " ".join(r["text"] for r in g)} for g in groups]
    return out


def take(order: list[dict], n: int, chosen: list[dict] | None = None) -> list[dict]:
    """차례대로 n개 — 이미 고른 단위와 문장을 나눠 가지는 단위는 건너뛴다."""
    chosen = list(chosen or [])
    used = {(m["p"], m["s"]) for u in chosen for m in u["members"]}
    for unit in order:
        if len(chosen) >= n:
            break
        keys = {(m["p"], m["s"]) for m in unit["members"]}
        if not keys & used:
            chosen.append(unit)
            used |= keys
    return chosen


def ranked_by(units: list[dict], field: str, positive_only: bool = False) -> list[dict]:
    return sorted((u for u in units if not positive_only or u[field] > 0), key=lambda u: (-u[field], u["p"], u["s"]))


def rrf(units: list[dict], lists: list[list[dict]]) -> list[dict]:
    score = {id(u): 0.0 for u in units}
    for ranked in lists:
        for rank, unit in enumerate(ranked, 1):
            score[id(unit)] += 1 / (60 + rank)
    return sorted(units, key=lambda u: (-score[id(u)], u["p"], u["s"]))


def fusion(units: list[dict], rerank_pool: int | None = None) -> list[dict]:
    """낱말 · 번호 · 의미 순위의 RRF. rerank_pool 이 있으면 교차 인코더 순위를 하나 더 넣는다(0 = 후보 전부,
    N = 앞의 RRF 상위 N개만 매김)."""
    lists = [ranked_by(units, "overlap", True), ranked_by(units, "code", True), ranked_by(units, "sim")]
    order = rrf(units, lists)
    if rerank_pool is None:
        return order
    return rrf(units, lists + [ranked_by(order[:rerank_pool] if rerank_pool else units, "rr")])


def pick(kind: str, units: list[dict], n: int, loose: bool) -> list[dict]:
    if not units or n < 1:
        return []
    if kind == "lexical" and loose:                      # answer.lead_sentences — 조각마다 앞에서부터 돌아가며
        pieces: dict[int, list[dict]] = {}
        for unit in units:
            pieces.setdefault(unit["p"], []).append(unit)
        order, depth = [], 0
        while any(depth < len(v) for v in pieces.values()):
            order += [v[depth] for v in pieces.values() if depth < len(v)]
            depth += 1
        return take(order, n)
    if kind == "lexical":                                # answer.sentences — 낱말 점수, 모자라면 조각 첫 문장 최대 3
        ranked = sorted((u for u in units if u["lex"] > 0), key=lambda u: (-u["lex"], u["p"], u["s"]))
        chosen = take(ranked, n)
        if len(chosen) < n:
            firsts = [u for u in units if u["s"] == 0 and u not in chosen]
            chosen = take(firsts, len(chosen) + max(0, min(n - len(chosen), 3)), chosen)
        return chosen
    if kind == "semantic":
        return take(sorted(units, key=lambda u: (-u["sim"], u["p"], u["s"])), n)
    if kind == "rerank":
        return take(sorted(units, key=lambda u: (-u["rr"], u["p"], u["s"])), n)
    if kind == "rerank12":                               # citation_hits --rerank-pool 12 — 결합 상위 12개만 다시 매김
        order = fusion(units)
        return take(sorted(order[:12], key=lambda u: (-u["rr"], u["p"], u["s"])) + order[12:], n)
    if kind == "fusion_rr":
        return take(fusion(units, 0), n)
    if kind == "fusion_rr12":
        return take(fusion(units, 12), n)
    return take(fusion(units), n)


def pooled(kind: str, h: list[dict], r: list[dict], k: int, loose: bool, minimum: int = 3) -> list[tuple]:
    """혼합 자리를 리랭커 점수로 나눈다 — 출처마다 minimum 자리를 먼저 주고, 나머지는 두 출처 후보를 점수 차례로."""
    orders = {"current": pick(kind, r, 999, loose), "history": pick(kind, h, 999, False)}
    pools = {s: (o[:12] if kind == "rerank12" else o) for s, o in orders.items()}
    chosen = {s: o[:minimum] for s, o in orders.items()}
    rest = sorted(((s, u) for s, o in pools.items() for u in o if u not in chosen[s]),
                  key=lambda x: (-x[1]["rr"], x[1]["p"], x[1]["s"]))
    total = sum(len(v) for v in chosen.values())
    for s, u in rest:
        if total >= k:
            break
        chosen[s].append(u)
        total += 1
    return [("current", u) for u in chosen["current"]] + [("history", u) for u in chosen["history"]]


def allocate(kind: str, mode: str, units: dict, loose: bool, k: int, per_source: bool = False,
             mixed_k: int | None = None, policy: str = "half") -> list[tuple]:
    h, r = units.get("history", []), units.get("current", [])
    if mode == "history":
        return [("history", u) for u in pick(kind, h, k, False)]
    if mode == "current":
        return [("current", u) for u in pick(kind, r, k, loose)]
    k = mixed_k or k
    if policy == "pooled" and kind in ("rerank", "rerank12"):
        return pooled(kind, h, r, k, loose)
    if per_source:
        r_n, h_n = k, k
    else:                                                # service.ask 의 혼합 자리 나누기
        r_all, h_all = pick(kind, r, k, loose), pick(kind, h, k, False)
        r_n = min(len(r_all), max((k + 1) // 2, k - len(h_all)))
        h_n = min(len(h_all), k - r_n)
    return [("current", u) for u in pick(kind, r, r_n, loose)] + [("history", u) for u in pick(kind, h, h_n, False)]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="citation_hits.py 결과 폴더(candidates.jsonl · questions.jsonl)")
    parser.add_argument("--split", default="dev")
    parser.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
    parser.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq")
    parser.add_argument("--work", type=Path, default=REPO / "artifacts/b-retrieval/work")
    parser.add_argument("--reranker", type=Path, default=REPO / "artifacts/models/ko-reranker-onnx")
    parser.add_argument("--selectors", default=",".join(SELECTORS))
    parser.add_argument("--json", type=Path, help="결과 JSON(기본 <폴더>/units.json, round2 만이면 units-round2.json)")
    parser.add_argument("--sections", default="budget,top3,round2", help="budget · top3 · round2 · round3 중에서")
    parser.add_argument("--rerank-seeded-only", action="store_true",
                        help="후보 기록에 있는 교차 인코더 점수만 쓴다(--rerank-pool 실행 결과용 — 상위 N 밖은 점수 없음). "
                             "이때 선택기는 rerank12 · fusion · semantic · lexical 만 낸다")
    args = parser.parse_args(argv)
    selectors = [s for s in args.selectors.split(",") if s]
    sections = {s for s in args.sections.split(",") if s}
    unit_kinds = ("sentence", "merged", "window") if sections & {"budget", "top3"} else ("sentence",)

    directory = args.data_root / args.split
    catalog = json.loads((directory / "corpus.json").read_text(encoding="utf-8"))
    questions = {q["id"]: q for q in SC.read_lines(directory / "questions.jsonl")}
    gold = {g["id"]: g for g in SC.read_lines(directory / "gold.jsonl")}
    candidates = {r["id"]: r for r in SC.read_lines(args.folder / "candidates.jsonl")}
    raw: dict[str, str] = {}

    e5 = local_embedder()
    vectors = VectorCache(args.work / "sentence-vectors.sqlite3", e5)
    reranker = CrossEncoder(args.reranker) if "rerank" in selectors or sections & {"round2", "round3"} else None

    starts: dict[str, list[int]] = {}
    blocks: dict[str, dict[int, tuple[int, int, int]]] = {}

    def table_block(path: str, number: int) -> tuple[int, int, int] | None:
        """줄 number 가 든 표 블록(첫 줄, 끝 줄, 글자 수). 표가 아니면 None."""
        if path not in blocks:
            lines, found, i = raw[path].split("\n"), {}, 0
            while i < len(lines):
                if lines[i].lstrip().startswith("|"):
                    j = i
                    while j + 1 < len(lines) and lines[j + 1].lstrip().startswith("|"):
                        j += 1
                    size = sum(len(x) + 1 for x in lines[i:j + 1]) - 1
                    for n in range(i, j + 1):
                        found[n] = (i, j, size)
                    i = j + 1
                else:
                    i += 1
            blocks[path] = found
        return blocks[path].get(number)

    def line_tables(path: str) -> list[int]:
        if path not in raw:
            raw[path] = (args.dataset_root / path).read_text(encoding="utf-8")
        if path not in starts:
            starts[path] = [a for a, _ in PH.line_table(raw[path])]
        return starts[path]

    # 문항마다 단위를 만들고 점수를 매긴다(정답은 보지 않는다)
    started, mismatch, prepared = time.monotonic(), 0, {}
    for qid, question in questions.items():
        row = candidates[qid]
        moment = datetime.fromisoformat(question["as_of"])
        reading = interpret(question["question"], now=moment, as_of=moment, scope=PH.SCOPE[question["mode"]])
        query = {t for t in terms(reading.question) if len(t) > 2}
        lowered = [c.casefold() for c in row["codes"]]
        q_vec, = e5.encode([reading.question], query=True)
        per_unit = {}
        for unit in unit_kinds:
            per_unit[unit] = {src: units_of(rows, unit) for src, rows in row["sources"].items()}
        everything = [u for by in per_unit.values() for us in by.values() for u in us]
        texts = list(dict.fromkeys(u["text"] for u in everything))
        sims = dict(zip(texts, (sum(a * b for a, b in zip(v, q_vec)) for v in vectors.encode(texts)[0])))
        if reranker:
            for rows in row["sources"].values():             # citation_hits 에서 이미 매긴 문장 점수는 그대로 쓴다
                for r in rows:
                    if r["rr"] is not None:
                        reranker.cache.setdefault((reading.question, r["text"]), r["rr"])
            if args.rerank_seeded_only:
                rr = {t: reranker.cache.get((reading.question, t), float("-inf")) for t in texts}
            else:
                rr = dict(zip(texts, reranker.scores(reading.question, texts)))
        for u in everything:
            u["overlap"] = len(query & set(terms(u["text"])))
            u["code"] = sum(1 for c in lowered if c in u["text"].casefold())
            u["lex"] = u["overlap"] + 2 * u["code"]
            u["sim"] = sims[u["text"]]
            u["rr"] = rr[u["text"]] if reranker else 0.0
            if len(u["members"]) == 1 and u["lex"] != u["members"][0]["lex"]:
                mismatch += 1
        pieces = {src: {} for src in row["sources"]}
        for src, rows in row["sources"].items():
            for r in sorted(rows, key=lambda r: (r["p"], r["s"])):
                pieces[src].setdefault(r["p"], []).append(r)
        # 표 행 후보 — (출처, 파일, 줄 번호) → 후보. 행 후보의 마지막 구간이 그 행 줄이다(앞 구간은 머리행).
        table_rows = {}
        for src, rows in row["sources"].items():
            for r in rows:
                if not r["spans"]:
                    continue
                path, a, _ = r["spans"][-1]
                lines = line_tables(path)
                number = bisect.bisect_right(lines, a) - 1
                if raw[path][a:].lstrip().startswith("|"):
                    table_rows[(src, path, number)] = r
        prepared[qid] = {"units": per_unit, "pieces": pieces, "loose": row["loose"], "table_rows": table_rows}
    scoring_seconds = time.monotonic() - started

    def spans_of(qid: str, chosen: list[tuple], expand: str) -> tuple[list[dict], int]:
        pieces, rows = prepared[qid]["pieces"], {}
        for src, unit in chosen:
            piece = pieces[src][unit["p"]]
            index = [piece.index(m) for m in unit["members"]]
            keep = set(index)
            if expand in ("pm1", "pm1rows", "pm1table"):
                keep |= {i for i in (min(index) - 1, max(index) + 1) if 0 <= i < len(piece)}
            for i in keep:
                rows[(src, unit["p"], piece[i]["s"])] = piece[i]
        if expand == "pm1table":                         # 표 행이면 그 표(800자 이하)의 후보 행 전부
            table_rows = prepared[qid]["table_rows"]
            for (src, _, _), r in list(rows.items()):
                if not r["spans"]:
                    continue
                path, a, _ = r["spans"][-1]
                number = bisect.bisect_right(line_tables(path), a) - 1
                block = table_block(path, number) if (src, path, number) in table_rows else None
                if block and block[2] <= TABLE_MAX:
                    for other in range(block[0], block[1] + 1):
                        neighbour = table_rows.get((src, path, other))
                        if neighbour is not None:
                            rows[(src, neighbour["p"], neighbour["s"])] = neighbour
        if expand == "pm1rows":                          # 표 행이면 같은 표의 위아래 행(구분선 · 표 밖은 넘지 않음)
            table_rows = prepared[qid]["table_rows"]
            for (src, _, _), r in list(rows.items()):
                if not r["spans"]:
                    continue
                path, a, _ = r["spans"][-1]
                number = bisect.bisect_right(line_tables(path), a) - 1
                if (src, path, number) not in table_rows:
                    continue
                for other in (number - 1, number + 1):
                    neighbour = table_rows.get((src, path, other))
                    if neighbour is not None:
                        rows[(src, neighbour["p"], neighbour["s"])] = neighbour
        hits = []
        for r in rows.values():
            for path, a, b in r["spans"]:
                if path not in raw:
                    raw[path] = (args.dataset_root / path).read_text(encoding="utf-8")
                hits.append({"path": path, "sha256": catalog["files"][path]["sha256"], "start": a, "end": b})
        return merge_whitespace(hits, raw), len(rows)

    def complete(qid: str, chosen: list[tuple], expand: str) -> tuple[bool, int, int]:
        hits, count = spans_of(qid, chosen, expand)
        return SC.evaluate(gold[qid], hits)["complete"], sum(h["end"] - h["start"] for h in hits), count

    # 정답 근거 구간(필수 구간이 있으면 그것) — 넘긴 글 중 정답 비율을 셀 때만 쓴다
    evidence_spans = {}
    for qid, g in gold.items():
        spans = {}
        for e in g["evidence"].values():
            for start, end in [(p["start"], p["end"]) for p in e.get("required_spans", [])] or [(e["start"], e["end"])]:
                spans.setdefault(e["path"], []).append((start, end))
        evidence_spans[qid] = spans

    def on_evidence(qid: str, hits: list[dict]) -> int:
        total = 0
        for h in hits:
            covered = []
            for start, end in sorted(evidence_spans[qid].get(h["path"], [])):
                a, b = max(start, h["start"]), min(end, h["end"])
                if a < b:
                    if covered and a <= covered[-1][1]:
                        covered[-1] = (covered[-1][0], max(covered[-1][1], b))
                    else:
                        covered.append((a, b))
            total += sum(b - a for a, b in covered)
        return total

    # 정답 근거가 두 문장 이상에 걸친 문항(② 후보 문장 기준) — 걸친 문장을 한 단위에 담아야 하는 문항
    spread = set()
    for qid, g in gold.items():
        for fact in g["required_evidence"]["all_of"]:
            for alternative in fact["any_of"]:
                for ref in alternative["all_of"]:
                    e = g["evidence"][ref]
                    rows = candidates[qid]["sources"].get(e["source"], [])
                    for start, end in [(p["start"], p["end"]) for p in e.get("required_spans", [])] or [(e["start"], e["end"])]:
                        over = [r for r in rows if any(p == e["path"] and a < end and start < b for p, a, b in r["spans"])]
                        whole = [r for r in over if any(p == e["path"] and a <= start and end <= b for p, a, b in r["spans"])]
                        if len(over) >= 2 and not whole:
                            spread.add(qid)

    def summary(values):
        ordered = sorted(values)
        return {"median": statistics.median(ordered), "p95": ordered[max(0, int(len(ordered) * 0.95) - 1)], "max": ordered[-1]}

    results = {"budget": [], "top3": [], "spread": sorted(spread), "lex_mismatch": mismatch,
               "scoring_seconds": round(scoring_seconds, 1)}
    print(f"# 인용 단위 모의 · {args.folder.name}\n")
    print(f"- 단위 점수 매기기 {scoring_seconds:.0f}초 · 문장 단위 낱말 점수 불일치 {mismatch}(0이어야 함)")
    print(f"- 정답 근거가 두 문장 이상에 걸친 문항: {len(spread)}\n")
    if "budget" in sections:
        print("## 자리 수 · 단위 · 확장 (완전 회수 · 넘긴 글자 중앙값)\n")
        print("| 단위 | 자리 | 확장 | " + " | ".join(selectors) + " | 글자 p95 / 최대 | 넘긴 문장 중앙 / 최대 |")
        print("|---|---|---|" + "---|" * len(selectors) + "---|---|")
        for unit, k, expand in BUDGET:
            cells, chars_all, counts_all, record = [], [], [], {"unit": unit, "k": k, "expand": expand}
            for kind in selectors:
                done, chars, counts, spread_done, by_mode = 0, [], [], 0, {}
                for qid, q in questions.items():
                    chosen = allocate(kind, q["mode"], prepared[qid]["units"][unit], prepared[qid]["loose"], k)
                    ok, size, count = complete(qid, chosen, expand)
                    done += ok
                    spread_done += ok and qid in spread
                    by_mode[q["mode"]] = by_mode.get(q["mode"], 0) + ok
                    chars.append(size)
                    counts.append(count)
                chars_all += chars
                counts_all += counts
                record[kind] = {"complete": done, "by_mode": by_mode, "spread": spread_done, "chars": summary(chars), "sentences": summary(counts)}
                cells.append(f"{done} · {statistics.median(chars):,.0f}자")
            c, n = summary(chars_all), summary(counts_all)
            print(f"| {unit} | {k} | {expand} | " + " | ".join(cells) + f" | {c['p95']:,} / {c['max']:,} | {n['median']:.0f} / {n['max']} |")
            results["budget"].append(record)

    if "top3" in sections:
        print(f"\n## 출처마다 상위 3단위 — 1위만 / 3개 합 / 하나 고르기 상한 (괄호: 두 문장 걸친 {len(spread)}문항 중)\n")
        print("| 단위 | 확장 | " + " | ".join(selectors) + " | 3개 합 글자 중앙 |")
        print("|---|---|" + "---|" * len(selectors) + "---|")
        for unit, expand in TOP3:
            cells, chars_all, record = [], [], {"unit": unit, "expand": expand}
            for kind in selectors:
                top1 = union = oracle = 0
                s_top1 = s_union = s_oracle = 0
                for qid, q in questions.items():
                    chosen = allocate(kind, q["mode"], prepared[qid]["units"][unit], prepared[qid]["loose"], 3, per_source=True)
                    by = {}
                    for src, u in chosen:
                        by.setdefault(src, []).append((src, u))
                    first = [items[0] for items in by.values()]
                    ok1 = complete(qid, first, expand)[0] if first else False
                    ok3, size, _ = complete(qid, chosen, expand)
                    chars_all.append(size)
                    ok_one = any(complete(qid, list(combo), expand)[0] for combo in itertools.product(*by.values())) \
                        if ok3 else False
                    top1, union, oracle = top1 + ok1, union + ok3, oracle + ok_one
                    if qid in spread:
                        s_top1, s_union, s_oracle = s_top1 + ok1, s_union + ok3, s_oracle + ok_one
                record[kind] = {"top1": top1, "union": union, "pick_one": oracle,
                                "spread": {"top1": s_top1, "union": s_union, "pick_one": s_oracle}}
                cells.append(f"{top1} / {union} / {oracle} ({s_top1} / {s_union} / {s_oracle})")
            print(f"| {unit} | {expand} | " + " | ".join(cells) + f" | {statistics.median(chars_all):,.0f}자 |")
            results["top3"].append(record)

    if "round2" in sections:
        kinds = [k for k in ROUND2_SELECTORS if reranker or "rr" not in k and k != "rerank"]
        if args.rerank_seeded_only:
            kinds = [k for k in kinds if k in ("lexical", "semantic", "fusion", "rerank12")]
        results["round2"] = []
        print("\n## 2차 조건 — 혼합 자리 · 표 이웃 행 · 교차 인코더 결합 (단일 8자리, 문장 단위)\n")
        print("| 확장 | 혼합 자리 | 선택기 | 완전 회수 | 과거 | 현재 | 혼합 | 넘긴 글자 중앙 / p95 / 최대 | 혼합 글자 중앙 / 최대 | "
              f"{BUDGET_CHARS:,}자 초과 | 넘긴 문장 중앙 / 최대 | 정답 근거 비율 |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for expand, mixed_k in ROUND2:
            for kind in kinds:
                done, by_mode, chars, mixed_chars, over, on, solved, counts = 0, {}, [], [], 0, 0, [], []
                for qid, q in questions.items():
                    chosen = allocate(kind, q["mode"], prepared[qid]["units"]["sentence"], prepared[qid]["loose"], 8,
                                      mixed_k=mixed_k)
                    hits, count = spans_of(qid, chosen, expand)
                    counts.append(count)
                    ok = SC.evaluate(gold[qid], hits)["complete"]
                    size = sum(h["end"] - h["start"] for h in hits)
                    done += ok
                    by_mode[q["mode"]] = by_mode.get(q["mode"], 0) + ok
                    chars.append(size)
                    if q["mode"] == "mixed":
                        mixed_chars.append(size)
                    over += size > BUDGET_CHARS
                    on += on_evidence(qid, hits)
                    if ok:
                        solved.append(qid)
                c, m, n = summary(chars), summary(mixed_chars), summary(counts)
                share = on / max(1, sum(chars))
                results["round2"].append({"expand": expand, "mixed_k": mixed_k, "selector": kind, "complete": done,
                                          "by_mode": by_mode, "chars": c, "mixed_chars": m, "sentences": n, "over_budget": over,
                                          "evidence_share": round(share, 3), "solved": solved})
                print(f"| {expand} | {mixed_k} | {kind} | {done} | {by_mode.get('history', 0)} | {by_mode.get('current', 0)} | "
                      f"{by_mode.get('mixed', 0)} | {c['median']:,.0f} / {c['p95']:,} / {c['max']:,} | "
                      f"{m['median']:,.0f} / {m['max']:,} | {over} | {n['median']:.0f} / {n['max']} | {share:.0%} |")
    if "round3" in sections:
        results["round3"] = []
        print("\n## 3차 조건 — 혼합 자리 · 배분 · 작은 표 통째 (단일 8자리, 문장 단위)\n")
        print("| 확장 | 혼합 자리 | 배분 | 선택기 | 완전 회수 | 과거 | 현재 | 혼합 | 넘긴 글자 중앙 / p95 / 최대 | 혼합 글자 중앙 / 최대 | "
              f"{BUDGET_CHARS:,}자 초과 | 넘긴 문장 중앙 / 최대 |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for expand, mixed_k, policy in ROUND3:
            for kind in ROUND3_SELECTORS:
                if policy == "pooled" and kind not in ("rerank", "rerank12"):
                    continue
                if args.rerank_seeded_only and kind == "rerank":
                    continue
                done, by_mode, chars, mixed_chars, over, solved, counts = 0, {}, [], [], 0, [], []
                for qid, q in questions.items():
                    chosen = allocate(kind, q["mode"], prepared[qid]["units"]["sentence"], prepared[qid]["loose"], 8,
                                      mixed_k=mixed_k, policy=policy)
                    hits, count = spans_of(qid, chosen, expand)
                    ok = SC.evaluate(gold[qid], hits)["complete"]
                    size = sum(h["end"] - h["start"] for h in hits)
                    done += ok
                    by_mode[q["mode"]] = by_mode.get(q["mode"], 0) + ok
                    chars.append(size)
                    counts.append(count)
                    if q["mode"] == "mixed":
                        mixed_chars.append(size)
                    over += size > BUDGET_CHARS
                    if ok:
                        solved.append(qid)
                c, m, n = summary(chars), summary(mixed_chars), summary(counts)
                results["round3"].append({"expand": expand, "mixed_k": mixed_k, "policy": policy, "selector": kind,
                                          "complete": done, "by_mode": by_mode, "chars": c, "mixed_chars": m,
                                          "sentences": n, "over_budget": over, "solved": solved})
                print(f"| {expand} | {mixed_k} | {policy} | {kind} | {done} | {by_mode.get('history', 0)} | "
                      f"{by_mode.get('current', 0)} | {by_mode.get('mixed', 0)} | {c['median']:,.0f} / {c['p95']:,} / "
                      f"{c['max']:,} | {m['median']:,.0f} / {m['max']:,} | {over} | {n['median']:.0f} / {n['max']} |")

    default = "units.json" if sections & {"budget", "top3"} else f"units-{'-'.join(sorted(sections))}.json"
    (args.json or args.folder / default).write_text(json.dumps(results, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
