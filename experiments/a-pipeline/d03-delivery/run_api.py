"""Compare both D03 inputs using the server's configured DeepSeek API."""
import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from optidocu.a_pipeline import a2
from optidocu.llm.client import DEFAULT_BASE_URL, DEFAULT_MODEL, ModelClient, ModelError, load_config

from run import ROOT, digest, intake, write_json
from ssh_api import SSHTransport


DELIVERY_WORDING = (
    "고객이 희망한 도착일은 각 물량·날짜·목적지와 함께 고객의 희망으로 명시한다. "
    "희망을 해당 날짜에 납품해 달라는 지시나 공급자 확약으로 바꾸지 말고, "
    "가능일 또는 확약일에 대한 회신을 별도로 요청한 경우에만 그 회신 요청을 적는다."
)


class APIClient(ModelClient):
    def __init__(self, config, log_path, transport=None):
        super().__init__(config)
        self.log_path = log_path
        self.transport = transport
        self.calls = []

    def _post(self, payload, audit):
        call = {"stage": audit["stage"], "attempt": audit["attempt"], "request": payload}
        self.calls.append(call)
        write_json(self.log_path, self.calls)
        print(self.log_path.stem, audit["stage"], "requested", flush=True)
        body = self.transport.post(payload, audit) if self.transport else super()._post(payload, audit)
        call["response"] = body
        write_json(self.log_path, self.calls)
        return body


class DeliveryWordingClient(APIClient):
    def complete(self, stage, instruction, payload, schema, **kwargs):
        if stage == "A2.extract":
            instruction += "\n" + DELIVERY_WORDING
        return super().complete(stage, instruction, payload, schema, **kwargs)


def run_arm(config, directory, arm, chunks, summary, transport=None, *, delivery_wording=False):
    client_type = DeliveryWordingClient if delivery_wording else APIClient
    client = client_type(config, directory / f"{arm}.calls.json", transport)
    result = {"sources": chunks, "requirements": [], "pending_review": []}
    try:
        result["requirements"] = a2.extract(client, chunks, pending=result["pending_review"])
        if not (result["requirements"] or result["pending_review"]):
            raise ValueError("Empty A2 output")
        summary["status"] = "ok"
    except ModelError as exc:
        summary.update(status="error", error=str(exc))
    finally:
        result.update(trace=client.trace, calls=client.calls)
        write_json(directory / f"{arm}.json", result)
        summary.update(requirements=len(result["requirements"]), pending_review=len(result["pending_review"]))
        summary["calls"] = []
        for raw, trace in zip(client.calls, client.trace, strict=True):
            request, response = raw["request"], raw.get("response", {})
            choice = (response.get("choices") or [{}])[0]
            usage = response.get("usage") or {}
            cache_tokens = {key: usage[key] for key in ("prompt_cache_hit_tokens", "prompt_cache_miss_tokens")
                            if isinstance(usage.get(key), int)}
            summary["calls"].append({
                **trace, "request_sha256": digest(request), "finish_reason": choice.get("finish_reason"),
                "temperature": request["temperature"], "max_tokens": request["max_tokens"],
                "seed": request.get("seed"), "response_format": request["response_format"]["type"],
                "thinking": request.get("thinking"), **cache_tokens,
            })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-number", type=int, required=True)
    parser.add_argument("--delivery-wording", action="store_true", help="Test delivery wording during A2 extraction")
    parser.add_argument("--ssh-host", help="Team server SSH destination running the model client")
    parser.add_argument("--server-checkout", help="Existing server checkout with its .venv and src")
    parser.add_argument("--ssh-identity", help="Optional SSH identity file on the local machine")
    args = parser.parse_args()
    if bool(args.ssh_host) != bool(args.server_checkout) or (args.ssh_identity and not args.ssh_host):
        parser.error("--ssh-host and --server-checkout are required together for SSH mode")
    transport = SSHTransport(args.ssh_host, args.server_checkout, args.ssh_identity) if args.ssh_host else None
    config = transport.settings() if transport else load_config()
    if not transport and (config.provider != "deepseek" or config.model != DEFAULT_MODEL["deepseek"]
            or config.json_mode != "object" or not config.api_key
            or config.base_url not in {DEFAULT_BASE_URL["deepseek"], DEFAULT_BASE_URL["deepseek"] + "/v1"}):
        raise SystemExit("The configured server must use the standard DeepSeek Flash model and JSON object mode")
    arms, provenance = intake()
    baseline = json.loads(Path(__file__).with_name("run-01.json").read_text())
    summary = {}
    for arm, chunks in arms.items():
        inputs = [{k: v for k, v in s.items() if k not in {"document_id", "chunk_id"}} for s in chunks]
        checksum = digest(inputs)
        if checksum != baseline["arms"][arm]["sources_sha256"]:
            raise ValueError(f"{arm} source contents differ from the local comparison")
        summary[arm] = {"status": "not_started", "source_count": len(chunks), "sources_sha256": checksum}
    prefix = "wording" if args.delivery_wording else "api"
    directory = ROOT / "artifacts/d03-delivery" / f"{prefix}-{args.run_number:02d}"
    directory.mkdir(parents=True, exist_ok=False)
    meta = {**provenance, "started_at": datetime.now(timezone.utc).isoformat(),
            "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "provider": config.provider, "model": config.model, "json_mode": config.json_mode,
            "max_tokens": config.max_tokens, "http_timeout_seconds": config.timeout,
            "transport": "ssh" if transport else "direct", "product_json_attempts_per_stage": 2,
            "variant": "delivery-wording" if args.delivery_wording else "baseline", "arms": summary}
    if args.delivery_wording:
        meta["added_instruction_sha256"] = hashlib.sha256(DELIVERY_WORDING.encode()).hexdigest()
    if transport:
        meta["model_client_sha256"] = transport.client_sha256
        meta["ssh_adapter_sha256"] = hashlib.sha256(Path(__file__).with_name("ssh_api.py").read_bytes()).hexdigest()
    write_json(directory / "metadata.json", meta)
    for arm, chunks in arms.items():
        try:
            run_arm(config, directory, arm, chunks, summary[arm], transport, delivery_wording=args.delivery_wording)
        finally:
            write_json(directory / "metadata.json", meta)
    print(directory / "metadata.json")
    if any(s["status"] != "ok" for s in summary.values()):
        raise SystemExit("An arm did not finish successfully; see metadata.json")


if __name__ == "__main__":
    main()
