"""API, durable worker, migrations and interrupted-run recovery commands."""
from __future__ import annotations

import argparse
import json
import time
from uuid import UUID

from optidocu.backend.config import Settings
from optidocu.backend.db import make_engine, migrate, session_factory
from optidocu.backend.service import Backend


def main():
    parser = argparse.ArgumentParser(prog="python -m optidocu.backend")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Start the HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8000, type=int)
    worker = commands.add_parser("worker", help="Process persisted queued runs")
    worker.add_argument("--once", action="store_true", help="Process at most one run, then exit")
    worker.add_argument("--poll-seconds", default=1.0, type=float)
    commands.add_parser("migrate", help="Apply checked-in schema migrations")
    recover = commands.add_parser("recover", help="Mark an interrupted running job failed after its worker has stopped")
    recover.add_argument("run_id", type=UUID)
    args = parser.parse_args()
    settings = Settings.from_env()
    settings.storage_root.mkdir(parents=True, exist_ok=True)
    if args.command == "serve":
        import uvicorn
        uvicorn.run("optidocu.backend.app:create_app", factory=True, host=args.host, port=args.port)
        return
    migrate(settings.database_url)
    if args.command == "migrate":
        print(json.dumps({"status": "migrated"}))
        return
    engine = make_engine(settings.database_url)
    try:
        service = Backend(settings, session_factory(engine))
        if args.command == "recover":
            service.recover_run(str(args.run_id))
            print(json.dumps({"run_id": str(args.run_id), "status": "failed"}))
            return
        if args.poll_seconds <= 0:
            parser.error("--poll-seconds must be positive")
        while True:
            run_id = service.work_once()
            if run_id:
                print(json.dumps({"run_id": run_id, "status": service.get_run(run_id)["status"]}), flush=True)
            if args.once:
                if run_id is None:
                    print(json.dumps({"status": "idle"}))
                return
            if run_id is None:
                time.sleep(args.poll_seconds)
    except KeyboardInterrupt:
        pass
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
