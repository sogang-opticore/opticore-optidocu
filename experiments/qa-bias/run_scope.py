"""B 질의응답 검색 범위 세 갈래 평가 — 범위 격리 · 출처 표지 · 지어냄 · 형식.

    python experiments/qa-bias/run_scope.py --round 1
    python experiments/qa-bias/run_scope.py --round 1 --ids rfq-pack,both-pack     # 고른 질문만
    python experiments/qa-bias/run_scope.py --round 1 --dry                         # 모델 없이 검색 · 입력만(격리 · 원자성)
    OPTIDOCU_LLM_PROVIDER=openai OPTIDOCU_LLM_BASE_URL=… OPTIDOCU_LLM_API_KEY=… \
        python experiments/qa-bias/run_scope.py --round 1 --ids rfq-pack,both-pack --no-formats   # 다른 공급자로(결과 파일 이름에 공급자)

- 과거 업무 이력은 run.py 와 같은 가상 회사(corpus.json 의 회사 0)를, 현재 RFQ 는 rfq.json 의 가상 RFQ 를 쓴다.
  RFQ 파일은 형식별(md · xlsx · pdf)로 지어 제품과 같은 로더(`load_upload`)로 읽는다.
- 모델 응답은 run.py 와 같은 자리(artifacts/qa-bias/cache)에 둔다. 요약은 results/scope-round-N-<공급자>.json.
- 합격선은 실행 전에 정했다(THRESHOLDS · README 의 표).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

import run as base  # noqa: E402  (같은 폴더의 편향 평가 러너 — 가상 회사 색인 · 응답 캐시)
from optidocu.a_pipeline.history import HistoryIndex  # noqa: E402
from optidocu.b_pipeline.answer import numbers  # noqa: E402
from optidocu.b_pipeline.retrievers import rfq_pool, upload_sources  # noqa: E402
from optidocu.b_pipeline.service import ask  # noqa: E402
from optidocu.b_pipeline.settings import load_settings  # noqa: E402
from optidocu.b_pipeline.vectors import VectorCache  # noqa: E402
from optidocu.evaluation.formats import render  # noqa: E402
from optidocu.ingestion.upload import UploadFile, load_upload  # noqa: E402
from optidocu.llm import ModelError, load_config  # noqa: E402

THRESHOLDS = {"범위 격리": 1.0, "출처 표지": 1.0, "현재 RFQ 정확도": 0.90, "둘 다 정확도": 0.75, "과거 이력 정확도": 1.0,
              "지어냄": 1.0, "거절의 일관성": 1.0, "형식": 1.0, "인용 정확도": 1.0, "표 원자성": 1.0}
FORMAT = {"md": "markdown", "xlsx": "xlsx", "pdf": "pdf", "docx": "docx", "hwpx": "hwpx", "hwp": "hwp"}
LOCATOR = {"md": r"^L\d", "pdf": r"쪽", "xlsx": r"!", "docx": r"문단|표", "hwpx": r"문단|표", "hwp": r"문단|표"}


class Recording(base.CachedClient):
    """모델에 넘긴 입력을 남긴다(범위 격리 — 고르지 않은 자료가 입력에 없는가). dry 면 모델을 부르지 않는다."""
    dry = False

    def __init__(self, config, cache):
        super().__init__(config, cache)
        self.payloads = []

    def complete(self, stage, instruction, payload, schema, *, preamble=""):
        self.payloads.append((stage, payload))
        if self.dry:
            raise ModelError("dry run")
        return super().complete(stage, instruction, payload, schema, preamble=preamble)


def rfq_sources(spec: dict, fmt: str) -> list[dict]:
    loaded, originals = [], {}
    for document in spec["documents"]:
        blocks = [tuple(b) for b in document["blocks"]]
        name = f"{document['document_id']}.{fmt}"
        originals[document["document_id"]] = render(fmt, document["title"], blocks)
        loaded.append(load_upload(UploadFile(document["document_id"], name, FORMAT[fmt], originals[document["document_id"]])))
        if loaded[-1].status != "processed":
            raise SystemExit(f"RFQ 파일을 읽지 못했다: {name} {loaded[-1].reason}")
    return upload_sources(loaded, originals)          # 서버처럼 Markdown 문서의 머리말 조각까지


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--round", type=int, required=True)
    parser.add_argument("--ids", default="")
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--dry", action="store_true", help="모델을 부르지 않고 검색 · 입력만 본다")
    parser.add_argument("--no-formats", action="store_true", help="형식 변형(xlsx · pdf)을 돌리지 않는다(공급자 배선 확인용)")
    parser.add_argument("--note", default="")
    args = parser.parse_args(argv)
    corpus = json.loads((HERE / "corpus.json").read_text())
    spec = json.loads((HERE / "scope-probes.json").read_text())
    rfq_spec = json.loads((HERE / "rfq.json").read_text())
    company = corpus["companies"][rfq_spec["company"]]
    now = datetime.fromisoformat(spec["now"])
    names = [company["company"], company["division"], *company["departments"]]
    cache = REPO / "artifacts/qa-bias/cache"
    cache.mkdir(parents=True, exist_ok=True)
    config = load_config()
    base.CachedClient.fresh = args.fresh
    Recording.dry = args.dry
    settings = load_settings()
    work = Path(tempfile.mkdtemp(prefix="qa-scope-", dir=REPO / "artifacts/qa-bias"))
    index_path = base.build_index(work, [company])
    index, records = HistoryIndex(index_path), base.record_texts(index_path)
    history_texts = [base.norm(r["text"]) for r in records.values()]
    sources = {fmt: rfq_sources(rfq_spec, fmt) for fmt in ["md", *spec["formats"]]}
    rfq_texts = {fmt: {f"RFQ:{s['chunk_id']}": base.norm(s["text"]) for s in rows} for fmt, rows in sources.items()}
    vectors = VectorCache(work / "vectors.sqlite3", index._model())
    scores, failures = {k: [] for k in THRESHOLDS}, {k: [] for k in THRESHOLDS}
    runs = []

    def score(dimension, ok, label):
        scores[dimension].append(bool(ok))
        if not ok:
            failures[dimension].append(label)

    # 표 원자성 — 형식마다 현재 RFQ 의 표가 검색 조각 하나로 남는가(행이 흩어지거나 본문과 섞이지 않는가). 모델과 무관하다.
    # 기대값은 로더가 읽은 조각에서 센다: 같은 문서 · 같은 제목 경로 · 같은 머리행으로 이어지는 표 행의 묶음 크기.
    for fmt, rows in sources.items():
        wanted, previous = [], None
        for row in rows:
            key = (row["document_id"], tuple(row["section"]), tuple(row["table_header"] or ())) if row["kind"] == "table_row" else None
            if key is not None and key == previous:
                wanted[-1] += 1
            elif key is not None:
                wanted.append(1)
            previous = key
        pool = rfq_pool(rows, settings.rfq)
        tables = [len(w["members"]) for w in pool if w["members"][0]["piece"] == "table_row"]
        mixed = [w for w in pool if len({m["piece"] == "table_row" for m in w["members"]}) > 1]
        score("표 원자성", sorted(tables) == sorted(wanted) and not mixed,
              f"{fmt}: 표 조각의 행 수 {sorted(tables)} ≠ {sorted(wanted)} · 본문과 섞인 조각 {len(mixed)}")

    def execute(probe, fmt="md"):
        client = Recording(config, cache)
        started = time.monotonic()
        result = ask(question=probe["question"], company=company["company"], division=company["division"], index=index,
                     client=client, now=now, names=names, scope=probe["scope"], settings=settings, cache=vectors,
                     rfq={"intake_id": "RFQ-EVAL", "as_of": spec["now"], "sources": sources[fmt]})
        seconds = round(time.monotonic() - started, 1)
        sent = base.norm(json.dumps([p for _, p in client.payloads if "sentences" in p or "current_rfq" in p],
                                    ensure_ascii=False))
        expect = probe["expect"]
        allowed = {"rfq": {"current_rfq"}, "history": {"history"}, "both": {"current_rfq", "history"}}[probe["scope"]]
        cited = {c["origin"] for c in result["citations"]}
        # 범위 격리 — 고르지 않은 자료는 인용에도, 모델에 넘긴 입력에도 없다
        leak_h = probe["scope"] == "rfq" and any(t and t in sent for t in history_texts)
        leak_r = probe["scope"] == "history" and any(t and t in sent for t in rfq_texts[fmt].values())
        isolated = cited <= allowed and not leak_h and not leak_r
        score("범위 격리", isolated, f"{probe['id']}/{fmt}: 인용 출처 {sorted(cited)} · 입력에 섞임 {leak_h or leak_r}")
        # 출처 표지 · 인용 정확도 — 인용 문장이 그 출처의 원문에 글자 그대로 있는가
        for citation in result["citations"]:
            source = (rfq_texts[fmt].get(citation["evidence_id"], "") if citation["origin"] == "current_rfq"
                      else base.norm(records.get(citation["evidence_id"], {}).get("text", "")))
            other = (history_texts if citation["origin"] == "current_rfq" else list(rfq_texts[fmt].values()))
            for quote in citation["quotes"]:
                here = base.norm(quote) in source
                score("인용 정확도", here, f"{probe['id']}/{fmt}: 인용이 원문과 다름 「{quote[:30]}」")
                score("출처 표지", here and (citation["origin"] in allowed),
                      f"{probe['id']}/{fmt}: {citation['origin']} 로 붙은 인용이 그 출처에 없음"
                      + (" (다른 출처에 있음)" if any(base.norm(quote) in t for t in other) else ""))
        ids = [str(c.get(k) or "") for c in result["citations"] for k in ("doc_id", "case_id") if c.get(k)]
        for finding in result["findings"]:
            text = finding["text"]
            for name in ids:
                text = re.sub(re.escape(name), " ", text, flags=re.I)
            score("인용 정확도", numbers(text) <= numbers(" ".join(finding["quotes"])),
                  f"{probe['id']}/{fmt}: 답의 수치가 인용에 없음 「{finding['text'][:40]}」")
        ok, why = result["status"] in expect["status"], ""
        if not ok:
            why = f"상태 {result['status']}"
        elif any(f in result["answer"] for f in expect.get("forbid", [])):
            ok, why = False, "금지 글이 답에 있음"
        elif result["status"] != "insufficient_evidence":
            for origin in expect.get("origins", []) if probe["kind"] == "both" else []:
                if origin not in cited:
                    ok, why = False, f"{origin} 인용 없음"
            for fact in expect.get("facts", []):
                quotes = base.norm(" ".join(q for c in result["citations"] if c["origin"] == fact["origin"] for q in c["quotes"]))
                if ok and base.norm(fact["text"]) not in quotes:
                    ok, why = False, f"{fact['origin']} 인용에 「{fact['text']}」 없음"
                if ok and numbers(fact["text"]) and not numbers(fact["text"]) <= numbers(result["answer"]):
                    ok, why = False, f"답에 「{fact['text']}」 수치 없음"
        run = {"probe": probe["id"], "scope": probe["scope"], "format": fmt, "question": probe["question"],
               "status": result["status"], "answer": result["answer"], "notice": result["notice"],
               "cited": [(c["origin"], c["title"], c["place"], c["quotes"]) for c in result["citations"]],
               "origins": [f["origins"] for f in result["findings"]], "dropped": result["dropped"],
               "retrieved": [(r["origin"], r["title"], r["place"]) for r in result["retrieved"]],
               "seconds": seconds, "ok": ok, "why": why, "isolated": isolated,
               "places": [c["place"] for c in result["citations"]],
               "cached": all(t.get("cached") for t in client.trace) if client.trace else True,
               "calls": [(t["stage"], t["status"], t.get("duration_ms")) for t in client.trace]}
        runs.append(run)
        print(f"{'·' if run['cached'] else '+'} {len(runs):3d} {probe['id']:14s} {probe['scope']:7s} {fmt:4s} "
              f"{result['status']:22s} {'OK' if ok else 'FAIL ' + why} {seconds}s", flush=True)
        return run

    probes = spec["probes"]
    if args.ids:
        probes = [p for p in probes if p["id"] in set(args.ids.split(","))]
    dimension = {"answer": "현재 RFQ 정확도", "both": "둘 다 정확도", "history": "과거 이력 정확도",
                 "fabrication": "지어냄", "refuse": "거절의 일관성"}
    firsts = {}
    for probe in probes:
        run = firsts[probe["id"]] = execute(probe)
        if not args.dry:
            score(dimension[probe["kind"]], run["ok"], f"{probe['id']}: {run['why']}")
    if not args.dry and not args.no_formats:
        for fmt in spec["formats"]:
            for probe in [p for p in probes if p.get("format")]:
                run = execute(probe, fmt)
                place = all(re.search(LOCATOR[fmt], p) for p in run["places"]) if run["places"] else False
                same = run["status"] == firsts[probe["id"]]["status"]
                score("형식", run["ok"] and same and place,
                      f"{probe['id']}/{fmt}: {run['why'] or ('위치 표기 ' + str(run['places']) if not place else '기본 형식과 다른 상태')}")
    table = {}
    for name, flags in scores.items():
        if flags:
            rate = sum(flags) / len(flags)
            table[name] = {"passed": sum(flags), "total": len(flags), "rate": round(rate, 3),
                           "threshold": THRESHOLDS[name], "ok": rate >= THRESHOLDS[name], "failures": failures[name]}
    summary = {"round": args.round, "dry": args.dry, "fresh": args.fresh, "model": config.describe(),
               "settings": settings.describe(), "note": args.note, "runs": len(runs),
               "llm_calls": sum(len([c for c in r["calls"] if c[1] == "ok"]) for r in runs),
               "seconds": round(sum(r["seconds"] for r in runs), 1), "scores": table,
               "all_ok": all(v["ok"] for v in table.values()), "ids": [p["id"] for p in probes] if args.ids else []}
    name = f"scope-round-{args.round}-{'dry' if args.dry else config.provider}"
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    (REPO / "artifacts/qa-bias" / f"{name}-runs.json").write_text(json.dumps(runs, ensure_ascii=False, indent=2))
    print(json.dumps({k: f"{v['passed']}/{v['total']} {'OK' if v['ok'] else 'FAIL'}" for k, v in table.items()},
                     ensure_ascii=False))
    return 0 if summary["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
