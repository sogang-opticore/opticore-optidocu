"""Check the installed B API via loopback HTTP, with real models and isolated SQLite storage."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from optidocu.a_pipeline.history import HistoryIndex, load_dataset_history


def check_example(dataset, result, is_view):
    citations = result["citations"]
    if is_view:
        # These six registered intake records list B-EM110 at the October cut-off.
        cases = {"H01", "H06", "H10", "H15", "H19", "H23"}
        if {c["case_id"] for c in citations} != cases or set(re.findall(r"\bH\d{2}\b", result["answer"])) != cases:
            raise ValueError("View answer or citations do not cover the six known intake cases")
        for citation in citations:
            relative = Path(citation["source"])
            if (len(relative.parts) != 5 or relative.parts[:3] != ("datasets", "automotive-rfq", "histories")
                    or relative.parent.name != citation["case_id"] or relative.suffix != ".md"):
                raise ValueError("Unexpected history source in the view answer")
            lines = (dataset / relative).read_text(encoding="utf-8-sig").splitlines()
            locations = [int(n) for n in re.findall(r"L(\d+)", citation["place"].rsplit(":", 1)[1])]
            if not locations or [lines[n - 1] for n in locations] != citation["quotes"]:
                raise ValueError("Cited history quote does not match its source lines")
        return "six_cases_and_source_lines"

    answer = result["answer"]
    day = re.search(r"(?:0?1\s*월\s*15\s*일|(?:2025[-./])?0?1[-./]15)", answer)
    clock = re.search(r"17\s*(?::\s*00|시)|오후\s*5\s*시", answer)
    location = any(c["case_id"] == "H01" and c["doc_id"] == "H01-INTAKE" and c["place"] == "L15"
                   for c in citations)
    if not (day and clock and location):
        raise ValueError("The answer must cite the H01 intake deadline in its source row")
    return "deadline_and_source_row"


def run(dataset, storage, require_provider=None):
    storage.mkdir(parents=True, exist_ok=True)
    registration = HistoryIndex(storage / "a-history.sqlite3").register(
        "가상회사", "부품", load_dataset_history(dataset))
    with tempfile.TemporaryDirectory(dir=storage) as tempdir, socket.socket() as listener:
        directory = Path(tempdir) / "directory.json"
        actor, bearer = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        directory.write_text(json.dumps({
            "scopes": [{"company": "가상회사", "division": "부품", "owner": "owner", "departments": {}}],
            "actor_tokens": {hashlib.sha256(actor.encode()).hexdigest(): "owner"}}))
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        base = f"http://127.0.0.1:{listener.getsockname()[1]}/api/v1/qa"
        env = dict(os.environ, OPTIDOCU_STORAGE_ROOT=str(storage),
                   OPTIDOCU_DATABASE_URL=f"sqlite:///{storage / 'http-state.sqlite3'}",
                   OPTIDOCU_REPOSITORY_ROOT=str(ROOT), OPTIDOCU_A_DIRECTORY=str(directory),
                   OPTIDOCU_API_TOKEN=bearer)
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "optidocu.backend.app:create_app", "--factory",
             "--fd", str(listener.fileno()), "--no-access-log", "--log-level", "warning"],
            env=env, pass_fds=(listener.fileno(),), cwd=ROOT)

        def request(route, body=None, authorized=True):
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {bearer}"}
            if authorized:
                headers["X-A-Actor-Key"] = actor
            req = Request(f"{base}/{route}", headers=headers,
                          data=json.dumps(body).encode() if body is not None else None)
            with urlopen(req, timeout=180) as response:
                return json.load(response)

        try:
            for _ in range(60):
                if server.poll() is not None:
                    raise RuntimeError("API exited during startup")
                try:
                    settings = request("settings")
                    break
                except URLError:
                    time.sleep(.25)
            else:
                raise RuntimeError("API did not start")
            try:
                request("settings", authorized=False)
            except HTTPError as error:
                if error.code != 401:
                    raise
            else:
                raise RuntimeError("API accepted an unauthenticated actor")
            body = {"company": "가상회사", "division": "부품", "scope": "history",
                    "as_of": "2025-10-01T09:00:00+09:00"}
            model = request("model")
            if require_provider and model["provider"] != require_provider:
                raise RuntimeError(f"Expected {require_provider}, got {model['provider']}")
            report = {"registered_cases": registration["cases"], "selector_config": settings["selector"],
                      "single_seats": settings["max_sentences"], "mixed_seats": settings["mixed_seats"],
                      "budget_chars": settings["budget_chars"], "provider": model["provider"], "model": model["model"],
                      "unauthorized_http": 401, "answers": []}
            for expect_view, question in [(False, "H01 접수 당시 회신 기한은 언제였어?"),
                                          (True, "B-EM110을 다룬 과거 요청을 모두 찾아줘.")]:
                result = request("ask", {**body, "question": question})
                meta = result["retrieval"]
                if (result["status"] != "answered" or not result["citations"] or not result["answer"]
                        or bool(meta.get("history_view")) != expect_view or not result["calls"]
                        or not any(call["status"] == "ok" for call in result["calls"])):
                    raise RuntimeError(f"Unexpected answer for {question}: {result['status']}, {meta}")
                if not expect_view and meta.get("effective_selector") != "rerank12":
                    raise RuntimeError(f"Expected local reranker. Got {meta}")
                report["answers"].append({
                    "question": question, "status": result["status"], "citations": len(result["citations"]),
                    "selector": "history_view" if expect_view else meta["effective_selector"],
                    "example_place": result["citations"][0]["place"], "source_check": check_example(dataset, result, expect_view),
                    "calls": result["calls"]})
            return report
        finally:
            server.terminate()
            server.wait(timeout=30)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--dataset-root", type=Path, default=ROOT)
    args.add_argument("--work", type=Path, required=True)
    args.add_argument("--require-provider", help="Fail if the configured model has a different provider")
    opts = args.parse_args()
    print(json.dumps(run(opts.dataset_root.resolve(), opts.work.resolve(), opts.require_provider), ensure_ascii=False, indent=2))
