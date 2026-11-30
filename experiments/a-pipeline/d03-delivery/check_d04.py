"""Check preservation of D04's explicit request for A to return a committed date."""
import argparse
import hashlib
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from run import ROOT, digest, intake_chunks, write_json
from run_api import DELIVERY_WORDING, run_arm
from ssh_api import SSHTransport


def control_input():
    chunks, provenance = intake_chunks("D04")
    line = {"kind": "lines", "start": 19, "end": 19}
    rows = [s for s in chunks if s["filename"] == "rfq.md" and s.get("locator") == line
            and s.get("kind") == "table_row" and s["role"] == "attachment"]
    expected = "요구ID: R05 · 요구: 11/21 C-RECV 도착 희망 · 근거·제출: 확약일은 A 회신 요청"
    if len(rows) != 1 or rows[0]["text"] != expected:
        raise ValueError("Expected the D04 R05 delivery terms at rfq.md line 19")
    return rows, provenance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-number", type=int, default=1)
    parser.add_argument("--product-only", action="store_true", help="Run only the current product instruction")
    parser.add_argument("--ssh-host", required=True)
    parser.add_argument("--server-checkout", required=True)
    parser.add_argument("--ssh-identity")
    args = parser.parse_args()
    rows, provenance = control_input()
    transport = SSHTransport(args.ssh_host, args.server_checkout, args.ssh_identity)
    config = transport.settings()
    directory = ROOT / "artifacts/d03-delivery" / f"d04-control-{args.run_number:02d}"
    directory.mkdir(parents=True, exist_ok=False)
    sources_sha256 = digest([{k: v for k, v in row.items() if k not in {"document_id", "chunk_id"}}
                             for row in rows])
    arms = ("product",) if args.product_only else ("baseline", "wording")
    summary = {arm: {"status": "not_started", "source_count": 1, "sources_sha256": sources_sha256}
               for arm in arms}
    meta = {**provenance, "started_at": datetime.now(timezone.utc).isoformat(), "input": "rfq.md#L19",
            "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "provider": config.provider, "model": config.model, "json_mode": config.json_mode,
            "transport": "ssh", "model_client_sha256": transport.client_sha256,
            "max_tokens": config.max_tokens, "product_json_attempts_per_stage": 2, "arms": summary}
    if not args.product_only:
        meta["added_instruction_sha256"] = hashlib.sha256(DELIVERY_WORDING.encode()).hexdigest()
    write_json(directory / "metadata.json", meta)
    for arm, metrics in summary.items():
        try:
            run_arm(config, directory, arm, rows, metrics, transport, delivery_wording=(arm == "wording"))
        finally:
            write_json(directory / "metadata.json", meta)
    print(directory / "metadata.json")
    if any(s["status"] != "ok" for s in summary.values()):
        raise SystemExit("A control arm failed; see metadata.json")


if __name__ == "__main__":
    main()
