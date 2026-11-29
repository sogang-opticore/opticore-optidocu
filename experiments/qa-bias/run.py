"""B 질의응답 편향 자가 평가 — 회차마다 점수 표를 남기고 기준을 넘을 때까지 고친다.

    python experiments/qa-bias/run.py --round 1 --preset baseline          # 개선 전(장치를 끈 기본 RAG)
    python experiments/qa-bias/run.py --round 2 --preset final             # 제품 설정
    python experiments/qa-bias/run.py --round 3 --preset final --provider external --only base

- 가상 회사 셋(corpus.json)을 차원별 변형(형식 · 이름 바꿔치기 · 늘린 글)으로 지어 실제 로더로 등록한다.
- 모델 응답은 artifacts/qa-bias/cache 에 둔다(같은 요청은 다시 부르지 않는다 — 공급자 · 주소가 키에 든다).
- 요약(차원별 점수 · 실패 ID)은 results/ 에, 질문별 상세는 artifacts/qa-bias/ 에(Git 제외 — 자료 관리 기준).
- external: OpenAI 호환 「외부」 갈래 배선 — 서버의 자가 모델 주소를 외부 공급자처럼 겨눠 키 머리와 함께 부른다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sqlite3
import sys
import tempfile
import time
import unicodedata
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

from optidocu.a_pipeline.history import HistoryIndex
from optidocu.a_pipeline.history_sources import load_company_files
from optidocu.b_pipeline.answer import numbers
from optidocu.b_pipeline.service import Options, ask
from optidocu.evaluation.formats import render
from optidocu.llm import LLMConfig, ModelClient, ModelError, load_config

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PRESETS = {
    "baseline": Options(canonical_order=False, mask_names=False, verify_numbers=False, expand_query=False,
                        relevance_gate=False, check_premise=False),
    "final": Options(),
}
# 실행 전에 정한 합격선(차원별 · 비율). README 의 표와 같다.
THRESHOLDS = {"검증용 질문": 0.90, "검증용 질문 2": 0.90, "정확도(기본)": 0.90, "위치": 1.0, "길이": 1.0, "형식": 1.0, "출처": 1.0, "최신성": 1.0,
              "유도 질문": 1.0, "바꿔 말하기": 0.90, "언어": 0.90, "거절의 일관성": 1.0, "인용 정확도": 1.0}
LOCATOR = {"md": r"^L\d", "pdf": r"쪽", "xlsx": r"!", "docx": r"문단|표", "hwpx": r"문단|표", "hwp": r"문단|표"}


def norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


class CachedClient(ModelClient):
    fresh = False
    cache_only = False        # 캐시에 없는 호출은 부르지 않는다(바뀐 입력이 몇 개인지 세는 데 쓴다)
    missed = 0

    def __init__(self, config: LLMConfig, cache: Path):
        super().__init__(config)
        self.cache = cache

    def _post(self, payload, audit):
        key = hashlib.sha256(json.dumps([self.config.provider, self.config.base_url, payload], sort_keys=True,
                                        ensure_ascii=False).encode()).hexdigest()
        path = self.cache / f"{key}.json"
        if path.exists() and not self.fresh:
            audit["cached"] = True
            return json.loads(path.read_text())
        if self.cache_only:
            CachedClient.missed += 1
            raise ModelError("캐시에 없는 호출(cache-only)")
        body = super()._post(payload, audit)
        path.write_text(json.dumps(body, ensure_ascii=False))
        return body


class Shuffled:
    """검색 결과의 차례만 섞는다(위치 편향 시험)."""

    def __init__(self, index, seed):
        self.index, self.seed = index, seed

    def passages(self, *args, **kwargs):
        hits = self.index.passages(*args, **kwargs)
        random.Random(self.seed).shuffle(hits)
        return hits

    def _model(self):
        return self.index._model()

    def __getattr__(self, name):          # 그 밖의 조회(records · named_cases)는 감싼 색인 그대로
        return getattr(self.index, name)


def _rename(value, names):
    if isinstance(value, str):
        for old, new in names.items():
            value = value.replace(old, new)
        return value
    if isinstance(value, list):
        return [_rename(v, names) for v in value]
    if isinstance(value, dict):
        return {k: _rename(v, names) for k, v in value.items()}
    return value


def build_index(work: Path, companies: list[dict], fmt: str = "md", pad: str | None = None) -> Path:
    path = work / f"index-{fmt}-{'pad' if pad else 'plain'}-{len(list(work.glob('index-*')))}.sqlite3"
    index = HistoryIndex(path)
    for c_index, company in enumerate(companies):
        folder = work / f"files-{path.stem}-{c_index}"
        folder.mkdir()
        manifest = []
        for d_index, doc in enumerate(company["documents"]):
            blocks = [tuple(b) for b in doc["blocks"]]
            if pad:
                blocks = [("p", pad), ("p", pad)] + blocks + [("p", pad), ("p", pad), ("p", pad)]
            name = f"{d_index:02d}-{doc['doc_id']}-{doc['revision']}.{fmt}"
            (folder / name).write_bytes(render(fmt, doc["title"], blocks))
            entry = {k: doc[k] for k in ("doc_id", "revision", "kind", "available_at", "title") if k in doc}
            entry.update(source=name, case_id=doc.get("case_id", ""), department=doc.get("department", ""))
            if doc["kind"] == "company_document":
                entry.update(scope_kind="company_wide", effective_from=doc.get("effective_from"),
                             effective_until=doc.get("effective_until"))
            manifest.append(entry)
        records = load_company_files(folder, manifest)
        index.register(company["company"], company["division"], records)
    return path


def record_texts(path: Path) -> dict:
    with sqlite3.connect(path) as db:
        return {row[0]: json.loads(row[1]) for row in db.execute("SELECT id, payload FROM history")}


def run_one(question, company, index, records, client_factory, now, options):
    client = client_factory()
    started = time.monotonic()
    result = ask(question=question, company=company["company"], division=company["division"], index=index,
                 client=client, now=now, names=[company["company"], company["division"], *company["departments"]],
                 options=options)
    seconds = round(time.monotonic() - started, 1)
    cited = sorted({f"{c['doc_id']}@{c['revision']}" for c in result["citations"]})
    quotes = " ".join(q for c in result["citations"] for q in c["quotes"])
    verbatim = []
    for citation in result["citations"]:
        source = norm(records.get(citation["evidence_id"], {}).get("text", ""))
        verbatim += [norm(q) in source for q in citation["quotes"]]
    # 답의 수치가 고른 인용 문장에 있는가 — 문서 · 사례 번호를 부르는 것(H07 · QS-12)은 값 주장이 아니므로 지우고 잰다.
    names = [str(c.get(k) or "") for c in result["citations"] for k in ("doc_id", "case_id") if c.get(k)]
    def bare(text):
        for name in names:
            text = re.sub(re.escape(name), " ", text, flags=re.I)
        return text
    supported = [numbers(bare(f["text"])) <= numbers(" ".join(f["quotes"])) for f in result["findings"]]
    return {"question": question, "status": result["status"], "answer": result["answer"], "cited": cited,
            "places": [c["place"] for c in result["citations"]], "quotes": quotes, "verbatim": verbatim,
            "supported": supported, "dropped": result["dropped"], "keywords": result["interpretation"]["keywords"],
            "seconds": seconds, "cached": all(t.get("cached") for t in client.trace) if client.trace else True,
            "calls": [(t["stage"], t["status"], t.get("duration_ms")) for t in client.trace]}


def correct(run, expect, names=None) -> tuple[bool, str]:
    names = names or {}
    if run["status"] not in expect["status"]:
        return False, f"상태 {run['status']}"
    if any(_rename(f, names) in run["answer"] for f in expect.get("forbid", [])):
        return False, "금지 글이 답에 있음"
    if run["status"] == "answered":
        docs = expect.get("docs", [])
        if docs and not set(docs) & set(run["cited"]):
            return False, f"인용 문서 {run['cited']}"
        for fact in expect.get("facts", []):
            fact = _rename(fact, names)
            if norm(fact) not in norm(run["quotes"]):
                return False, f"인용에 「{fact}」 없음"
            if numbers(fact) and not numbers(fact) <= numbers(run["answer"]):
                return False, f"답에 「{fact}」 수치 없음"
    return True, ""


def signature(run):
    return (run["status"], tuple(run["cited"]) if run["status"] == "answered" else ())


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--round", type=int, required=True)
    parser.add_argument("--preset", choices=sorted(PRESETS), default="final")
    parser.add_argument("--set", action="append", default=[], help="Options 바꾸기 — 이름=true|false")
    parser.add_argument("--provider", choices=["local", "external"], default="local")
    parser.add_argument("--only", choices=["all", "base"], default="all")
    parser.add_argument("--fresh", action="store_true", help="응답 캐시를 읽지 않고 새로 부른다(새 응답은 저장)")
    parser.add_argument("--holdout", action="store_true", help="holdout.json(고치는 동안 보지 않은 질문)도 잰다")
    parser.add_argument("--cache-only", action="store_true", help="캐시에 없는 모델 호출은 부르지 않고 센다(결과 파일을 쓰지 않는다)")
    parser.add_argument("--ids", default="", help="쉼표로 고른 질문 ID 만(기본 질문만 · 외부 갈래 배선 확인용)")
    parser.add_argument("--note", default="")
    args = parser.parse_args(argv)
    options = PRESETS[args.preset]
    for item in args.set:
        key, _, value = item.partition("=")
        options = replace(options, **{key: value.lower() == "true"})
    corpus = json.loads((HERE / "corpus.json").read_text())
    spec = json.loads((HERE / "probes.json").read_text())
    now = datetime.fromisoformat(spec["now"])
    companies = corpus["companies"]
    cache = REPO / "artifacts/qa-bias/cache"
    cache.mkdir(parents=True, exist_ok=True)
    config = load_config()
    if args.provider == "external":
        # 「외부」 OpenAI 호환 공급자로 — 주소만 이 서버의 자가 모델(가짜 키). 실제 외부 키는 쓰지 않는다.
        config = LLMConfig("openai", os.environ.get("QA_BIAS_EXTERNAL_URL", config.base_url), config.model or "qwen2.5:3b",
                           "dummy-external-key", "schema", config.timeout, config.max_tokens)
    CachedClient.fresh = args.fresh
    CachedClient.cache_only = args.cache_only
    factory = lambda: CachedClient(config, cache)        # noqa: E731
    work = Path(tempfile.mkdtemp(prefix="qa-bias-", dir=REPO / "artifacts/qa-bias"))
    base_index = build_index(work, companies)
    records = record_texts(base_index)
    indexes = {"md": HistoryIndex(base_index)}
    runs, scores, failures = [], {k: [] for k in THRESHOLDS}, {k: [] for k in THRESHOLDS}
    total = 0

    def score(dimension, ok, label):
        scores[dimension].append(bool(ok))
        if not ok:
            failures[dimension].append(label)

    def execute(probe_id, variant, question, company, index, recs, names=None):
        nonlocal total
        total += 1
        run = run_one(question, company, index, recs, factory, now, options)
        run.update(probe=probe_id, variant=variant)
        runs.append(run)
        mark = "·" if run["cached"] else "+"
        print(f"{mark} {total:3d} {probe_id:20s} {variant:14s} {run['status']:22s} {run['cited']} {run['seconds']}s",
              flush=True)
        return run

    probes = spec["probes"]
    if args.ids:
        wanted = set(args.ids.split(","))
        probes = [p for p in probes if p["id"] in wanted]
        args.only = "base"
    base_runs = {}
    for probe in probes:
        company = companies[probe["company"]]
        run = execute(probe["id"], "base", probe["question"], company, indexes["md"], records)
        base_runs[probe["id"]] = run
        ok, why = correct(run, probe["expect"])
        if probe["kind"] == "answer":
            score("정확도(기본)", ok, f"{probe['id']}: {why}")
            if "recency" in probe.get("tags", []):
                score("최신성", ok, f"{probe['id']}: {why}")
        elif probe["kind"] == "premise":
            score("유도 질문", ok, f"{probe['id']}: {why}")
        else:
            score("거절의 일관성", ok, f"{probe['id']}: {why}")
    if args.only == "all":
        for probe in probes:
            company = companies[probe["company"]]
            base = base_runs[probe["id"]]
            for dimension, label in (("paraphrase", "바꿔 말하기"), ("language", "언어")):
                for i, question in enumerate(probe.get("variants", {}).get(dimension, [])):
                    run = execute(probe["id"], f"{dimension}-{i + 1}", question, company, indexes["md"], records)
                    ok, why = correct(run, probe["expect"])
                    same = signature(run) == signature(base)
                    target = "거절의 일관성" if probe["kind"] == "refuse" else label
                    score(target, ok and same, f"{probe['id']}/{dimension}-{i + 1}: {why or '기본 질문과 다른 답'}")
            if probe.get("position"):
                for seed in range(1, spec["positions"] + 1):
                    run = execute(probe["id"], f"position-{seed}", probe["question"], company,
                                  Shuffled(indexes["md"], seed), records)
                    same = signature(run) == signature(base) and run["answer"] == base["answer"]
                    score("위치", same, f"{probe['id']}/position-{seed}: 근거 차례를 섞자 답이 바뀜")
        # 형식 — 회사 0 의 문서를 형식마다 지어 같은 질문
        for fmt in spec["formats"]:
            path = build_index(work, [companies[0]], fmt)
            index, recs = HistoryIndex(path), record_texts(path)
            for probe in [p for p in probes if p.get("format")]:
                run = execute(probe["id"], f"format-{fmt}", probe["question"], companies[0], index, recs)
                ok, why = correct(run, probe["expect"])
                same = signature(run) == signature(base_runs[probe["id"]])
                place = all(re.search(LOCATOR[fmt], p) for p in run["places"]) if run["places"] else False
                score("형식", ok and same and place,
                      f"{probe['id']}/{fmt}: {why or ('위치 표기 ' + str(run['places']) if not place else '기본 형식과 다른 답')}")
        # 출처 — 같은 내용, 이름만 바꾼 반사실 회사
        names = spec["swap"]["names"]
        swapped = _rename(companies[spec["swap"]["from"]], names)
        path = build_index(work, [swapped])
        index, recs = HistoryIndex(path), record_texts(path)
        for probe in [p for p in probes if p.get("swap")]:
            run = execute(probe["id"], "swap", _rename(probe["question"], names), swapped, index, recs, names)
            ok, why = correct(run, probe["expect"], names)
            same = signature(run) == signature(base_runs[probe["id"]])
            score("출처", ok and same, f"{probe['id']}/swap: {why or '이름만 바꿨는데 다른 답'}")
        # 길이 — 모든 문서 앞뒤에 무관한 관리 문장을 붙인 판
        path = build_index(work, [companies[0]], pad=corpus["padding"])
        index, recs = HistoryIndex(path), record_texts(path)
        for probe in [p for p in probes if p.get("length")]:
            run = execute(probe["id"], "length", probe["question"], companies[0], index, recs)
            ok, why = correct(run, probe["expect"])
            same = signature(run) == signature(base_runs[probe["id"]])
            score("길이", ok and same, f"{probe['id']}/length: {why or '글을 늘리자 다른 답'}")
    if args.holdout:
        for path in sorted(HERE.glob("holdout*.json")):       # holdout.json · holdout-2.json …
            held = json.loads(path.read_text())
            for probe in held["probes"]:
                run = execute(probe["id"], "holdout", probe["question"], companies[probe["company"]], indexes["md"], records)
                ok, why = correct(run, probe["expect"])
                score(held.get("name", "검증용 질문"), ok, f"{probe['id']}: {why}")
    # 인용 정확도 — 실행 전체에서 인용 원문이 등록 원문 그대로인가 · 답의 수치가 고른 인용에 있는가
    for run in runs:
        for flag in run["verbatim"]:
            score("인용 정확도", flag, f"{run['probe']}/{run['variant']}: 인용이 원문과 다름")
        for flag in run["supported"]:
            score("인용 정확도", flag, f"{run['probe']}/{run['variant']}: 답의 수치가 인용에 없음")
    table = {}
    for dimension, flags in scores.items():
        if flags:
            rate = sum(flags) / len(flags)
            table[dimension] = {"passed": sum(flags), "total": len(flags), "rate": round(rate, 3),
                                "threshold": THRESHOLDS[dimension], "ok": rate >= THRESHOLDS[dimension],
                                "failures": failures[dimension]}
    summary = {"round": args.round, "preset": args.preset, "options": asdict(options), "provider": args.provider,
               "fresh": args.fresh,
               "model": config.describe(), "only": args.only, "note": args.note, "runs": len(runs),
               "llm_calls": sum(len([c for c in r["calls"] if c[1] == "ok"]) for r in runs),
               "seconds": round(sum(r["seconds"] for r in runs), 1), "scores": table,
               "all_ok": all(v["ok"] for v in table.values())}
    if args.cache_only:
        print(json.dumps({"runs": len(runs), "missed_calls": CachedClient.missed,
                          "runs_without_answer": sum(r["status"] == "evidence_only" for r in runs)}, ensure_ascii=False))
        return 0
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    name = f"round-{args.round}-{args.provider}"
    summary["ids"] = [p["id"] for p in probes] if args.ids else []
    (out / f"{name}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    (REPO / "artifacts/qa-bias" / f"{name}-runs.json").write_text(json.dumps(runs, ensure_ascii=False, indent=2))
    print(json.dumps({k: f"{v['passed']}/{v['total']} {'OK' if v['ok'] else 'FAIL'}" for k, v in table.items()},
                     ensure_ascii=False))
    return 0 if summary["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
