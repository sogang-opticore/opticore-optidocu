"""Run the production answer pipeline on the catalog-isolated development split, then grade answers.

Use citation_answer.py score --condition product --product-check --out <private artifacts>.
Search and sentence selection use local models. Only the answer and fact judge call the API.
"""
from __future__ import annotations

import hashlib
import json
import os
import statistics
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

import citation_judge as judge
import product_hits as ph
from optidocu.a_pipeline.history import HistoryIndex
from optidocu.a_pipeline.history_sources import _file_records
from optidocu.a_pipeline.retrieval import local_embedder
from optidocu.b_pipeline import service
from optidocu.b_pipeline.retrievers import upload_sources
from optidocu.b_pipeline.settings import load_settings
from optidocu.b_pipeline.vectors import VectorCache
from optidocu.ingestion.upload import UploadFile, load_upload
from optidocu.llm.client import DEFAULT_PREAMBLE, ModelClient, ModelError


def digest(value):
    # ModelClient serializes payload/schema in insertion order; even a reordered prompt must miss the cache.
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def validated_bytes(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Catalog hash mismatch in {path.name}")
    return data


def read_jsonl(data):
    return [json.loads(line) for line in data.splitlines() if line.strip()]


def build_inputs(catalog, root, work, cases):
    # A catalog explicitly limits the visible documents in each development scenario.
    embedder = ph.CachedEmbedder(local_embedder(), work / "vectors.sqlite")
    index = HistoryIndex(work / f"history-{digest(catalog)[:16]}.sqlite", embedder=embedder)
    cache = VectorCache(work / "vectors.sqlite", embedder)
    rfqs = {}
    unreadable = set()
    for case in sorted(cases):
        records = []
        for path in catalog["cases"][case]["history"]:
            data = validated_bytes(root / path, catalog["files"][path]["sha256"])
            parts = Path(path).parts
            case_id = parts[1] if parts[0] == "histories" else ""
            meta = {"source": path, "doc_id": path, "revision": "1", "case_id": case_id,
                    "available_at": ph.EARLY, "kind": "historical_reply" if case_id else "company_document"}
            try:
                records.extend(_file_records(data, meta))
            except ValueError:
                unreadable.add(path)
        index.register(ph.COMPANY, case, records)
        loaded, originals = [], {}
        for n, path in enumerate(catalog["cases"][case]["current"]):
            doc_id = f"F{n}"
            data = validated_bytes(root / path, catalog["files"][path]["sha256"])
            originals[doc_id] = data
            item = load_upload(UploadFile(doc_id, Path(path).name, "markdown", data))
            if item.status == "processed":
                loaded.append(item)
            else:
                unreadable.add(path)
        rfqs[case] = upload_sources(loaded, originals)
    return index, cache, rfqs, sorted(unreadable)


class CachedClient(ModelClient):
    """Memoize only identical, schema-validated API responses for paired comparisons."""
    def __init__(self, cache, release_cpu=None, inputs_only=False):
        super().__init__()
        self.cache = cache
        self.release_cpu = release_cpu
        self.keys = []
        self.reused = 0
        self.inputs_only = inputs_only

    def complete(self, stage, instruction, payload, schema, *, preamble=DEFAULT_PREAMBLE):
        if not (stage.startswith("B.answer") or stage.startswith("eval.judge")):
            raise ValueError(f"Only answer and grading calls are allowed in this development run: {stage}")
        if self.release_cpu:
            self.release_cpu()
            self.release_cpu = None
        key = digest([self.config.base_url, self.chat_model, self.config.provider, self.config.json_mode,
                      self.config.max_tokens, stage, instruction, payload, schema.model_json_schema(), preamble])
        self.keys.append(key)
        if self.inputs_only:
            raise ModelError("Input fingerprint recorded offline")
        path = self.cache / f"{key}.json"
        if path.is_file():
            result = schema.model_validate_json(path.read_bytes())
            self.reused += 1
            return result
        result = super().complete(stage, instruction, payload, schema, preamble=preamble)
        scratch = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            scratch.write_text(result.model_dump_json(), encoding="utf-8")
            try:
                # Concurrent comparisons must all use the first completed sample for this request.
                os.link(scratch, path)
            except FileExistsError:
                return schema.model_validate_json(path.read_bytes())
        finally:
            scratch.unlink(missing_ok=True)
        return result


class SingleFact(BaseModel):
    verdict: Literal["맞음", "틀림", "빠짐"]
    reason: str


def grade_facts(client, payload):
    ids = [fact["id"] for fact in payload["facts"]]
    for stage, instruction in (
        ("eval.judge", judge.INSTRUCTION),
        ("eval.judge.retry-ids", judge.INSTRUCTION + "\n입력 facts의 각 id를 정확히 한 번씩 복사한다. 모든 id를 판정한다."),
    ):
        result = client.complete(stage, instruction, payload, judge.Verdict)
        labels = {fact.id: fact.verdict for fact in result.facts}
        if set(labels) == set(ids) and len(result.facts) == len(ids):
            return labels
    # A malformed whole-list response cannot establish a missing fact. Ask the same rubric
    # once per fact with a single verdict field so attribution is unambiguous.
    labels = {}
    instruction = judge.INSTRUCTION + "\n이번에는 facts에 한 사실만 있다. 그 사실의 verdict와 reason만 반환한다."
    for fact in payload["facts"]:
        result = client.complete("eval.judge.single", instruction, {**payload, "facts": [fact]}, SingleFact)
        labels[fact["id"]] = result.verdict
    return labels


def run(args):
    if args.split != "dev" or args.product_check is None:
        raise ValueError("Product dev scoring requires an explicit --product-check or --no-product-check")
    if args.limit_dev < 0:
        raise ValueError("--limit-dev must be nonnegative")
    if not 1 <= args.workers <= 12:
        raise ValueError("--workers must be between 1 and 12")
    directory = args.data_root / "dev"
    manifest = json.loads((directory / "MANIFEST.json").read_bytes())

    def read_input(name):
        return validated_bytes(directory / name, manifest["files"][name]["sha256"])

    questions = read_jsonl(read_input("questions.jsonl"))
    if len(questions) != manifest["questions"] or len({q["id"] for q in questions}) != len(questions):
        raise ValueError("Development question count or IDs differ from the manifest")
    if args.limit_dev:
        questions = questions[:args.limit_dev]
    catalog = json.loads(read_input("corpus.json"))
    work = args.shared_cache or args.out / "cache"
    responses = work / "api"
    responses.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    cases = {row["case"] for row in questions}
    index, vectors, rfqs, unreadable = build_inputs(catalog, args.dataset_root, work, cases)
    print(f"Registered {len(cases)} development catalogs, {len(unreadable)} unreadable documents", flush=True)

    settings = load_settings()
    opts = {"expand_query": service.Options().expand_query, "relevance_gate": True}
    if not args.product_check:
        opts["answer_relation_check"] = False
    # The pre-view frozen service has no history_views field; its behavior is already views off.
    if args.views is True or (args.views is False and hasattr(service.Options, "history_views")):
        opts["history_views"] = args.views
    if args.trim_per_finding is not None:
        opts["trim_per_finding"] = args.trim_per_finding
    if args.focused is not None:
        opts["preserve_focused_citations"] = args.focused
    options = service.Options(**opts)
    release_id = manifest["files"]["questions.jsonl"]["sha256"]
    cpu = threading.Lock()
    log_lock = threading.Lock()
    audit_path = args.out / "api-events.jsonl"

    def audit(client):
        if client.trace:
            with log_lock, audit_path.open("a", encoding="utf-8") as output:
                for event in client.trace:
                    output.write(json.dumps(event, ensure_ascii=False) + "\n")

    def answer(q):
        # ORT inference is local and sequential; overlap only the remote answer calls.
        with_cpu = False
        def release():
            nonlocal with_cpu
            if with_cpu:
                cpu.release()
                with_cpu = False

        client = CachedClient(responses, release, args.inputs_only)
        try:
            cpu.acquire()
            with_cpu = True
            moment = datetime.fromisoformat(q["as_of"])
            scope = ph.SCOPE[q["mode"]]
            rfq = {"intake_id": q["case"], "as_of": q["as_of"], "sources": rfqs[q["case"]]}
            result = service.ask(question=q["question"], company=ph.COMPANY, division=q["case"], index=index,
                                 client=client, now=moment, as_of=moment, scope=scope, options=options,
                                 rfq=rfq if scope != "history" else None, settings=settings, cache=vectors)
            if result["status"] == "evidence_only" and not args.inputs_only:
                raise ValueError(f"{q['id']} answer call failed: {result['notice']}")
            selector = result["retrieval"].get("effective_selector", "legacy")
            if args.require_selector and selector != args.require_selector:
                raise ValueError(f"Expected selector {args.require_selector}, got {selector}")
            return {"id": q["id"], "mode": q["mode"], "status": result["status"],
                    "answer": "\n".join(f["text"] for f in result["findings"]),
                    "citations": [c["evidence_id"] for c in result["citations"]], "selector": selector,
                    "drop_reasons": dict(Counter(d["reason"].partition(":")[0] for d in result["dropped"])),
                    "input_keys": client.keys, "reused": client.reused,
                    "timing_ms": result["timing_ms"]}
        finally:
            release()
            audit(client)

    def collect(pool, func, rows, stage):
        futures = [pool.submit(func, r) for r in rows]
        result = []
        for future in as_completed(futures):
            result.append(future.result())
            if len(result) % 25 == 0 or len(result) == len(rows):
                print(f"{stage} {len(result)}/{len(rows)}", flush=True)
        return sorted(result, key=lambda r: r["id"])

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        answers = collect(pool, answer, questions, "answers")
    output_name = "input-fingerprints.jsonl" if args.inputs_only else "answers.jsonl"
    (args.out / output_name).write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in answers))
    if args.inputs_only:
        summary = {"dev_questions": len(answers), "questions_with_input": sum(bool(a["input_keys"]) for a in answers),
                   "effective_selector": dict(Counter(a["selector"] for a in answers)),
                   "unreadable": unreadable, "api_attempts": 0,
                   "duration_s": round(time.monotonic() - started, 1)}
        (args.out / "input-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps(summary), flush=True)
        return 0
    # Only after every product answer is finalized does the grading phase read the development gold.
    gold = {r["id"]: r for r in read_jsonl(read_input("gold.jsonl"))}
    by_id = {q["id"]: q for q in questions}

    def grade(a):
        item = gold[a["id"]]
        facts = [{"id": f["id"], "claim": f["claim"]} for f in item["required_evidence"]["all_of"]]
        labels = {f["id"]: "빠짐" for f in facts}
        client = CachedClient(responses)
        if a["answer"].strip():
            payload = {"question": by_id[a["id"]]["question"], "expected_answer": item["expected_answer"],
                       "facts": facts, "answer": a["answer"]}
            try:
                labels = grade_facts(client, payload)
            finally:
                audit(client)
        return {"id": a["id"], "mode": a["mode"], "perfect": all(v == "맞음" for v in labels.values()),
                "counts": dict(Counter(labels.values())), "judge_reused": client.reused}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        grades = collect(pool, grade, answers, "graded")
    (args.out / "grades.jsonl").write_text("".join(json.dumps(g) + "\n" for g in grades))
    events = read_jsonl(audit_path.read_bytes()) if audit_path.exists() else []
    usage = Counter()
    totals = Counter()
    drop_reasons = Counter()
    for answer_row in answers:
        drop_reasons.update(answer_row["drop_reasons"])
    times = sorted(a["timing_ms"]["total_ms"] for a in answers)
    for e in events:
        usage.update(e.get("usage", {}))
    for g in grades:
        totals.update(g["counts"])
    summary = {"dev_questions": len(questions), "dev_sha256": release_id, "drop_reasons": dict(drop_reasons),
               "perfect": sum(g["perfect"] for g in grades),
               "perfect_by_mode": {mode: sum(g["perfect"] for g in grades if g["mode"] == mode)
                                   for mode in ("history", "current", "mixed")}, "facts": dict(totals),
               "status": dict(Counter(a["status"] for a in answers)), "product_check": args.product_check,
               "options": opts, "settings": settings.describe(), "effective_selector": dict(Counter(a["selector"] for a in answers)),
               "api_model": ModelClient().config.describe()["model"], "api_attempts": dict(Counter(e["stage"] for e in events)),
               "usage": dict(usage), "answer_reuses": sum(a["reused"] for a in answers),
               "judge_reuses": sum(g["judge_reused"] for g in grades), "unreadable": unreadable,
               "duration_s": round(time.monotonic() - started, 1), "product_ms_p50_p95": [
                   statistics.median(times), times[max(0, int(len(times)*0.95) - 1)]]}
    (args.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0
