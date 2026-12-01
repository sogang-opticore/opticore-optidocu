"""Generate paired product answers and judge them against time-scoped registered sources.

Run answers on each code revision with the same corpus, question file and model.
Only the judge's verbatim decisions and aggregate metrics are publication artifacts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path.insert(0, str(REPO / "src"))
from optidocu.a_pipeline.history import HistoryIndex, load_dataset_history
from optidocu.b_pipeline.service import Options, ask
from optidocu.b_pipeline.vectors import VectorCache
from optidocu.llm import ModelClient

CONFIG = TOOLS.parent / "configs"
QUESTIONS = CONFIG / "history-view-questions.json"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class Verdict(BaseModel):
    A_assessment: str
    B_assessment: str
    winner: Literal["A", "B", "tie", "neither"]
    rationale: str


class JudgeClient(ModelClient):
    def _content(self, body):
        parsed = super()._content(body)
        self.verbatim = (body["choices"][0]["message"]["content"] if "choices" in body else parsed)
        return parsed


def audit_inventory(config, moment):
    """Independent docket for checking cohort size, dates and identity even when a system misses a case."""
    registry = read(REPO / config["corpus"])
    base = REPO / "datasets/automotive-rfq"
    snapshot = base / registry["reference"]
    if hashlib.sha256(snapshot.read_bytes()).hexdigest() != registry["reference_sha256"]:
        raise ValueError("Unexpected source snapshot")
    metadata = {d["path"]: d for d in read(snapshot)["documents"]}
    lookup, docket = {}, {}
    for kind, paths in registry["sources"].items():
        for path in paths:
            doc = metadata[path]
            if datetime.fromisoformat(doc["available_at"]) > moment:
                continue
            content = (REPO / path).read_bytes()
            if hashlib.sha256(content).hexdigest() != doc["sha256"]:
                raise ValueError(f"Unexpected source content: {path}")
            lines = content.decode("utf-8-sig").splitlines()
            lookup[doc["doc_id"], doc["doc_revision"]] = (path, lines)
            if kind == "assignment":
                docket[path] = {i: line for i, line in enumerate(lines[:25], 1)
                                if re.search(r"요청번호|대상|작성·발행", line)}
    return lookup, docket


def evidence_for(answer, lookup):
    cites = []
    for citation in answer["citations"]:
        path, lines = lookup[citation["doc_id"], citation["revision"]]
        place = citation["place"].split(":")[-1].split(" · ")[0]
        cited = set()
        for start, end in re.findall(r"L(\d+)(?:-L?(\d+))?", place):
            first, last = int(start), int(end or start)
            if first < 1 or last < first or last > len(lines):
                raise ValueError(f"Bad citation: {path} {place}")
            cited.update(range(first, last + 1))
        if not cited:
            raise ValueError(f"Missing line position: {path} {place}")
        cites.append({"n": citation["n"], "file": path,
                      "original": {i: lines[i - 1] for i in sorted(cited)}})
    return {"status": answer["status"], "answer": answer["answer"], "notice": answer["notice"],
            "citations": cites}


def answers(args):
    from product_dev import CachedClient

    config = read(QUESTIONS)
    moment = datetime.fromisoformat(config["as_of"])
    lookup, _ = audit_inventory(config, moment)
    args.work.mkdir(parents=True, exist_ok=True)
    index = HistoryIndex(args.work / "a-history.sqlite3")
    # Upsert identical documents on each invocation to backfill new parse-time projections.
    registration = index.register("가상회사", "부품", load_dataset_history(REPO))
    vectors = VectorCache(args.work / "b-qa-vectors.sqlite3", index._model())
    response_cache = args.work / "answers"
    response_cache.mkdir(exist_ok=True)
    results = {}
    values = {}
    if args.history_views is not None:
        if args.history_views or hasattr(Options, "history_views"):
            values["history_views"] = args.history_views
    if args.focused is not None:
        values["preserve_focused_citations"] = args.focused
    options = Options(**values)
    for item in config["questions"]:
        started = time.monotonic()
        client = CachedClient(response_cache)
        response = ask(question=item["question"], company="가상회사", division="부품", index=index,
                       client=client, scope="history", now=moment, as_of=moment, cache=vectors, options=options)
        if response["status"] == "evidence_only":
            raise RuntimeError(f'{item["id"]}: {response["notice"]}')
        results[item["id"]] = {"output": evidence_for(response, lookup), "model": response["model"],
                               "retrieval": response["retrieval"], "calls": client.trace,
                               "reused": client.reused, "input_keys": client.keys,
                               "elapsed_s": round(time.monotonic() - started, 2)}
        write(args.output, {"as_of": config["as_of"], "registered": registration, "items": results})


def judge(args, client_factory=JudgeClient):
    config = read(QUESTIONS)
    _, docket = audit_inventory(config, datetime.fromisoformat(config["as_of"]))
    baseline, views = read(args.frozen), read(args.views)
    questions = config["questions"]
    if any(record["as_of"] != config["as_of"] or set(record["items"]) != {q["id"] for q in questions}
           for record in (baseline, views)):
        raise ValueError("Incomplete or incompatible answer pair")
    prompt = (CONFIG / "history-view-judge.txt").read_text()
    rng = random.Random(20261201)
    labels = ["A", "B"] * ((len(questions) + 1) // 2)
    labels = labels[:len(questions)]
    rng.shuffle(labels)
    verdicts = []
    for q, view_label in zip(questions, labels, strict=True):
        before = baseline["items"][q["id"]]["output"]
        after = views["items"][q["id"]]["output"]
        data = {"question": q["question"], "as_of": config["as_of"], "registered_intake_docket": docket,
                "A": after if view_label == "A" else before, "B": before if view_label == "A" else after}
        if q.get("previous_id"):
            data["intended_previous_question"] = next(item["question"] for item in questions
                                                      if item["id"] == q["previous_id"])
        started = time.monotonic()
        client = client_factory()
        verdict = client.complete("eval.history_views", prompt, data, Verdict)
        winner = (("views" if verdict.winner == view_label else "frozen")
                  if verdict.winner in {"A", "B"} else verdict.winner)
        verdicts.append({"id": q["id"], "view_label": view_label, "winner": winner,
                         "raw_verdict": client.verbatim, "elapsed_s": round(time.monotonic() - started, 2), "model": client.config.model,
                         "resolved_model": client.trace[-1].get("resolved_model"), "calls": [
                             {key: t.get(key) for key in ("status", "usage")} for t in client.trace]})
        write(args.output, verdicts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    gen = modes.add_parser("answers")
    gen.add_argument("--history-views", action=argparse.BooleanOptionalAction, default=None)
    gen.add_argument("--focused", action=argparse.BooleanOptionalAction, default=None)
    gen.add_argument("--work", type=Path, required=True)
    gen.add_argument("--output", type=Path, required=True)
    compare = modes.add_parser("judge")
    compare.add_argument("--frozen", type=Path, required=True)
    compare.add_argument("--views", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    opts = parser.parse_args()
    (answers if opts.mode == "answers" else judge)(opts)
