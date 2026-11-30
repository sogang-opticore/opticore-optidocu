"""Run the paired D03 input comparison against an already-running loopback Ollama."""
import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from optidocu.a_pipeline import a2, sources
from optidocu.backend.config import Settings
from optidocu.backend.db import make_engine, migrate, session_factory
from optidocu.backend.inputs import DatasetInputs
from optidocu.backend.service import Backend
from optidocu.llm.client import LLMConfig, ModelClient


ROOT = Path(__file__).resolve().parents[3]
MODEL = "qwen2.5:3b"
MAX_OUTPUT = 4096


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def intake_chunks(case):
    reader = DatasetInputs(ROOT)
    packet = reader.load(case, "intake")
    paths = json.loads((ROOT / "configs/dev8-intakes.json").read_text())[case][:2]
    if packet.split != "development" or [Path(p).name for p in paths] != ["request-mail.md", "rfq.md"]:
        raise ValueError(f"Unexpected {case} intake configuration")
    allowed = {doc["path"]: doc for doc in packet.documents}
    files, documents = [], []
    for path in paths:
        doc = allowed[path]
        data = reader._read(path, business_document=True)
        reader._verify(data, doc)
        files.append((Path(path).name, data))
        documents.append({k: doc[k] for k in ("doc_id", "path", "sha256")})
    with TemporaryDirectory() as temp:
        directory = Path(temp).resolve()
        url = f"sqlite:///{directory}/state.sqlite3"
        migrate(url)
        engine = make_engine(url)
        try:
            backend = Backend(Settings(ROOT, directory, url), session_factory(engine))
            record = backend.create_intake(files, customer_request_id=packet.request_id,
                                           customer_request_rev=packet.request_rev,
                                           received_at=datetime.fromisoformat(packet.as_of))
            chunks, warnings = sources.collect(backend, record["id"])
        finally:
            engine.dispose()
    if warnings:
        raise ValueError(f"Source warnings: {warnings}")
    return chunks, {
        "case": packet.case_key, "stage": packet.stage, "as_of": packet.as_of,
        "packet_sha256": packet.packet_sha256, "allowlist_sha256": packet.allowlist_sha256,
        "documents": documents,
    }


def intake():
    chunks, provenance = intake_chunks("D03")
    table = [s for s in chunks if s["filename"] == "rfq.md" and s.get("kind") == "table_row"
             and s.get("table_header") == ["요구ID", "요구 내용", "적용"]]
    labels = [s["text"].partition(" · ")[0] for s in table]
    if labels != [f"요구ID: R{i:02d}" for i in range(1, 8)]:
        raise ValueError(f"The seven RFQ rows were not found: {labels}")
    combined = [s for s in chunks if s["filename"] == "request-mail.md" or s in table]
    mail = [s for s in combined if s["filename"] == "request-mail.md"]
    if (not all(s["role"] == "attachment" for s in table)
            or not mail or not all(s["role"] == "rfq" for s in mail)
            or not any(s["chunk_id"].endswith("#header") for s in mail)
            or combined[0] not in mail or [s for s in combined if s not in mail] != table):
        raise ValueError("Unexpected roles, ordering or email header")
    return {"table": table, "table-mail": combined}, provenance


class ObservedClient(ModelClient):
    def __init__(self, base_url, output):
        super().__init__(LLMConfig("local", base_url + "/v1", MODEL, None,
                                   timeout=240, max_tokens=MAX_OUTPUT))
        self.base_url = base_url
        self.output = output
        self.calls = []

    def _post(self, payload, audit):
        call = {"stage": audit["stage"], "attempt": audit["attempt"], "request": payload}
        self.calls.append(call)
        write_json(self.output, self.calls)
        print(self.output.stem, len(self.calls), audit["stage"], "requested", flush=True)
        try:
            body = super()._post(payload, audit)
            call["response"] = body
            with urlopen(self.base_url + "/api/ps", timeout=10) as response:
                runners = json.load(response)["models"]
            runner = next(model for model in runners if model["name"] == MODEL)
            context = runner["context_length"]
            # Qwen's byte-level tokenization plus a conservative chat-template allowance.
            # Count both the system instructions (incl. schema) and every user/retry message.
            prompt_bound = 128 + sum(len(m["content"].encode()) + 16 for m in payload["messages"])
            call.update(context_length=context, model_digest=runner["digest"],
                        prompt_token_upper_bound=prompt_bound)
            usage = body["usage"]
            if prompt_bound + payload["max_tokens"] >= context or usage["total_tokens"] >= context:
                raise RuntimeError("Unverified input/output context headroom")
            print(self.output.stem, usage, body["choices"][0]["finish_reason"], flush=True)
            return body
        except Exception as exc:
            call["error"] = str(exc)
            raise
        finally:
            write_json(self.output, self.calls)


def run_arm(base_url, directory, name, chunks):
    client = ObservedClient(base_url, directory / f"{name}.calls.json")
    pending = []
    result = {"sources": chunks, "requirements": [], "pending_review": pending}
    try:
        result["requirements"] = a2.extract(client, chunks, pending=pending)
        if not result["requirements"] and not pending:
            raise ValueError("A2 produced no requirements or pending decisions")
    except Exception as exc:
        result["error"] = str(exc)
        raise
    finally:
        result.update(trace=client.trace, calls=client.calls)
        write_json(directory / f"{name}.json", result)
    calls = []
    for call, trace in zip(client.calls, client.trace, strict=True):
        calls.append({**trace, "request_sha256": digest(call["request"]),
                      "finish_reason": call["response"]["choices"][0]["finish_reason"],
                      "context_length": call["context_length"], "model_digest": call["model_digest"],
                      "prompt_token_upper_bound": call["prompt_token_upper_bound"]})
    inputs = [{k: v for k, v in chunk.items() if k not in {"document_id", "chunk_id"}}
              for chunk in chunks]
    return {"source_count": len(chunks), "sources_sha256": digest(inputs),
            "requirements": len(result["requirements"]), "pending_review": len(pending), "calls": calls}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=11531)
    parser.add_argument("--run-number", type=int, required=True)
    args = parser.parse_args()
    name = f"run-{args.run_number:02d}"
    directory = ROOT / "artifacts/d03-delivery" / name
    directory.mkdir(parents=True, exist_ok=False)
    base_url = f"http://127.0.0.1:{args.port}"
    arms, provenance = intake()
    with urlopen(base_url + "/api/version", timeout=10) as response:
        version = json.load(response)["version"]
    meta = {**provenance, "started_at": datetime.now(timezone.utc).isoformat(),
            "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "model": MODEL, "ollama_version": version, "base_url": base_url, "seed": 7,
            "temperature": 0, "max_tokens": MAX_OUTPUT, "json_mode": "schema", "arms": {}}
    for arm, chunks in arms.items():
        write_json(directory / f"{arm}.sources.json", chunks)
    for arm, chunks in arms.items():
        meta["arms"][arm] = run_arm(base_url, directory, arm, chunks)
        write_json(directory / "metadata.json", meta)
    print(directory / "metadata.json")


if __name__ == "__main__":
    main()
