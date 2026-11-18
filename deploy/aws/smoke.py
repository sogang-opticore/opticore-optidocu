"""Check the deployed API and optionally exercise all three D01 stub stages.

Run inside the API container; the API token comes from its environment.
Only run IDs and status summaries are printed. --run creates durable synthetic
demo records and document copies in the deployment's existing storage.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    token = os.environ.get("OPTIDOCU_API_TOKEN")
    if not token:
        raise SystemExit("A nonempty OPTIDOCU_API_TOKEN is required.")

    def request(path, *, body=None, authenticated=True):
        headers = {"Authorization": "Bearer " + token} if authenticated else {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = Request(args.base_url.rstrip("/") + path, headers=headers,
                      data=json.dumps(body).encode() if body is not None else None)
        with urlopen(req, timeout=10) as response:
            return response.status, json.load(response)

    _, health = request("/health", authenticated=False)
    if health != {"status": "ok", "mode": "stub"}:
        raise RuntimeError("Unexpected health or execution mode.")
    try:
        request("/api/v1/cases", authenticated=False)
    except HTTPError as exc:
        if exc.code != 401:
            raise RuntimeError("Unauthenticated request did not return 401.") from None
    else:
        raise RuntimeError("API accepted a request without authentication.")
    _, cases = request("/api/v1/cases")
    keys = {case["case_key"] for case in cases["cases"]}
    if keys != {f"D{i:02}" for i in range(1, 9)}:
        raise RuntimeError("Expected the eight development cases D01-D08.")
    print(json.dumps({"health": "ok", "auth": "enforced", "development_cases": len(keys)}))
    if not args.run:
        return

    previous = None
    for stage in ("intake", "collection", "pre_submission"):
        payload = {"case_key": "D01", "stage": stage, "mode": "stub"}
        if previous:
            payload["previous_run_id"] = previous
        status, run = request("/api/v1/runs", body=payload)
        if status != 202:
            raise RuntimeError("Run creation did not return 202.")
        run_id = run["id"]
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            _, state = request("/api/v1/runs/" + run_id)
            if state["status"] in ("succeeded", "failed"):
                break
            time.sleep(1)
        else:
            raise RuntimeError(f"Worker timeout: {run_id}")
        if state["status"] != "succeeded":
            raise RuntimeError(f"Run failed: {run_id}; code={state.get('error', {}).get('code')}")
        if [step["name"] for step in state["steps"]] != ["extraction", "retrieval", "assessment", "draft", "validation"]:
            raise RuntimeError("Unexpected pipeline stages.")
        if not all(step["status"] == "succeeded" for step in state["steps"]):
            raise RuntimeError("A pipeline stage was not successful.")
        _, result = request("/api/v1/runs/" + run_id + "/result")
        if result["mode"] != "stub":
            raise RuntimeError("Unexpected result mode.")
        print(json.dumps({"case_key": "D01", "stage": stage, "run_id": run_id, "status": "succeeded", "mode": "stub"}))
        previous = run_id


if __name__ == "__main__":
    main()
