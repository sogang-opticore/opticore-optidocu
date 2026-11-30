"""Replay the nine product-prompt runs offline and verify complete requests and final A2 state."""
import argparse
import hashlib
import json
import subprocess
from collections import Counter
from pathlib import Path

from optidocu.a_pipeline import a2
from optidocu.llm.client import LLMConfig, ModelClient
from run import ROOT, digest, write_json


HERE = Path(__file__).resolve().parent


class Replay(ModelClient):
    def __init__(self, config, calls):
        super().__init__(config)
        self.calls = iter(calls)

    def _post(self, payload, audit):
        saved = next(self.calls, None)
        if saved is None or payload != saved["request"] or audit["stage"] != saved["stage"]:
            raise RuntimeError(f"Saved request differs from product {audit['stage']}")
        return saved["response"]


def check_run(path, arm, expected_source, metadata, request_ids, tokens):
    raw = json.loads(path.read_text())
    meta = metadata["arms"][arm]
    sources = [{k: v for k, v in row.items() if k not in {"document_id", "chunk_id"}} for row in raw["sources"]]
    if digest(sources) != expected_source or meta["sources_sha256"] != expected_source:
        raise ValueError(f"Unexpected source hash for {path}")

    config = LLMConfig("deepseek", "", metadata["model"], None, metadata["json_mode"],
                       max_tokens=metadata["max_tokens"])
    replay = Replay(config, raw["calls"])
    pending = []
    requirements = a2.extract(replay, raw["sources"], pending=pending)
    if (next(replay.calls, None) is not None or requirements != raw["requirements"]
            or pending != raw["pending_review"]):
        raise ValueError(f"Final A2 result differs for {path}")

    requests = []
    for saved, trace in zip(raw["calls"], meta["calls"], strict=True):
        response = saved["response"]
        identifier = response["id"]
        checksum = digest(saved["request"])
        if (checksum != trace["request_sha256"] or identifier != trace["request_id"]
                or identifier in request_ids or trace["status"] != "ok"
                or response["choices"][0]["finish_reason"] != "stop"):
            raise ValueError(f"Invalid provider request in {path}")
        request_ids.add(identifier)
        requests.append(checksum)
        tokens.update({k: response["usage"][k] for k in ("prompt_tokens", "completion_tokens", "total_tokens")})
    return {"run": path.parent.name, "arm": arm, "requirements": len(requirements), "pending": len(pending),
            "result_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "request_sha256": requests}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saved-dir", type=Path, default=ROOT / "artifacts/d03-delivery")
    parser.add_argument("--output", type=Path, help="Write a shareable summary for the clean product checkout")
    args = parser.parse_args()
    baseline = json.loads((HERE / "run-01.json").read_text())
    control = json.loads((HERE / "d04-control.json").read_text())
    source_hashes = {arm: meta["sources_sha256"] for arm, meta in baseline["arms"].items()}
    source_hashes["product"] = control["arms"]["baseline"]["sources_sha256"]
    generation_commits, request_ids, tokens = set(), set(), Counter()
    rows = []
    runs = [(f"api-{i:02d}", ("table", "table-mail")) for i in (4, 5, 6)]
    runs += [(f"d04-control-{i:02d}", ("product",)) for i in (2, 3, 4)]
    for run, arms in runs:
        directory = args.saved_dir / run
        metadata = json.loads((directory / "metadata.json").read_text())
        generation_commits.add(metadata["git_head"])
        for arm in arms:
            rows.append(check_run(directory / f"{arm}.json", arm, source_hashes[arm], metadata, request_ids, tokens))
    print(f"Verified {len(request_ids)} distinct requests and {len(rows)} final A2 results; {tokens['total_tokens']} tokens.")
    if args.output:
        dirty = subprocess.check_output(["git", "status", "--porcelain", "--", "src/optidocu"], cwd=ROOT)
        if dirty:
            raise ValueError("Commit the product source before publishing its replay identity")
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        summary = {"generated_with": sorted(generation_commits), "verified_with": head,
                   "model": "deepseek-flash", "source_sha256": source_hashes, "usage": dict(tokens),
                   "api_requests": len(request_ids), "replay_api_requests": 0, "runs": rows}
        write_json(args.output, summary)


if __name__ == "__main__":
    main()
