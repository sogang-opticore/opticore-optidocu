"""Measure a small, predeclared set of A2 checks using loopback Ollama."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

from optidocu.a_pipeline import a2
from optidocu.ingestion.header import parse_header
from optidocu.ingestion.splitter import split_body
from optidocu.llm.client import LLMConfig, ModelClient, ModelError

ROOT = Path(__file__).resolve().parents[3]
MODEL = "qwen2.5:3b"
HOST = "http://127.0.0.1:11434"
RFQ = "datasets/automotive-rfq/rfqs/D03/rfq.md"
DRAWING = "datasets/automotive-rfq/rfqs/D07/DWG-B-EM310.md"
# Checks operate on attributable, response-required summaries, excluding pending candidates.
# Each tuple requires its concept expressions to coexist in one such summary.
SCENARIOS = [
    ("D07-dimension", "D07", DRAWING, 14, {}),
    ("D07-report", "D07", DRAWING, 19, {
        "angle_in_report": [r"기준\s*A|A\s*기준", r"각도", r"성적서", r"기록|기재"],
        "holes_in_report": [r"(?:세|3\s*개?의?)\s*홀", r"위치", r"성적서", r"기록|기재"],
    }),
    ("D03-delivery", "D03", RFQ, 19, {
        "sample_date_requested": [r"샘플.{0,20}(?:11/14|11월\s*14일)", r"희망|요청"],
        "production_date_requested": [r"양산.{0,20}(?:12/12|12월\s*12일)", r"희망|요청"],
        "arrival_site": [r"B-RECV", r"도착"],
    }),
]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def source_row(case, path, line, allowed):
    if path not in allowed[case]:
        raise ValueError(f"Unlisted dev intake: {case} {path}")
    raw = (ROOT / path).read_bytes()
    lines = raw.decode().splitlines()
    header = parse_header(lines)
    pieces, _ = split_body(lines, header.end_line, path)
    piece, = [p for p in pieces if p.start == p.end == line]
    doc = header.fields["문서번호"]
    data = {
        "chunk_id": f"{doc}#L{line}", "document_id": doc, "filename": Path(path).name,
        "text": piece.text, "section": list(piece.section), "kind": piece.kind,
        "locator": {"kind": "lines", "start": line, "end": line},
        "origins": [{"kind": "lines", "lines": f"L{line}-L{line}"}],
        "table_header": list(piece.table_header or ()), "is_drawing": doc.startswith("DWG-"),
    }
    return data, digest(raw)


class LimitedClient(ModelClient):
    def __init__(self, limit):
        super().__init__(LLMConfig("local", HOST + "/v1", MODEL, None, timeout=90, max_tokens=2048))
        self.limit = limit
        self.requests = 0

    def _post(self, payload, audit):
        if self.requests >= self.limit:
            raise ModelError("model request limit reached")
        self.requests += 1
        return super()._post(payload, audit)


def report(name, row, requirements, pending, checks):
    replies = [r for r in requirements if r["response_required"]]
    grounded = []
    for reply in replies:
        if any(c["chunk_id"] == row["chunk_id"] and c["quote"] and c["quote"] in row["text"]
               for c in reply["citations"]):
            grounded.append(reply["text"])
    observed = {
        check: any(all(re.search(p, text, re.I) for p in patterns) for text in grounded)
        for check, patterns in checks.items()
    }
    if name == "D07-dimension":
        observed["no_standalone_reply"] = not replies
    return {"requirements": len(requirements), "reply_required": len(replies),
            "with_source_quote": len(grounded), "pending": len(pending), "checks": observed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=4, choices=range(1, 9))
    args = parser.parse_args()
    with urlopen(HOST + "/api/tags", timeout=5) as response:
        model, = [m for m in json.load(response)["models"] if m["name"] == MODEL]
    allowed = json.loads((ROOT / "configs/dev8-intakes.json").read_bytes())
    client = LimitedClient(args.limit)
    result = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "commit": subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
        "a2_sha256": digest(Path(a2.__file__).read_bytes()),
        "runner_sha256": digest(Path(__file__).read_bytes()),
        "model": MODEL, "model_digest": model["digest"], "temperature": 0, "seed": 7,
        "max_tokens": client.config.max_tokens, "timeout_s": client.config.timeout,
        "request_limit": args.limit, "scenarios": [],
    }
    for name, case, path, line, checks in SCENARIOS:
        row, input_digest = source_row(case, path, line, allowed)
        outcome = {"name": name, "source_path": path, "line": line, "file_sha256": input_digest,
                   "chunk_text_sha256": digest(row["text"].encode())}
        start = len(client.trace)
        if client.requests >= args.limit:
            outcome["status"] = "skipped_limit"
        else:
            try:
                pending = []
                requirements = a2.extract(client, [row], pending=pending)
                outcome.update(status="ok", **report(name, row, requirements, pending, checks))
            except ModelError as exc:
                outcome.update(status="failed", reason=str(exc))
        outcome["calls"] = [
            {k: v for k, v in entry.items() if k in ("stage", "attempt", "status", "usage", "duration_ms")}
            for entry in client.trace[start:]
        ]
        result["scenarios"].append(outcome)
    result["model_requests"] = client.requests
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
