"""Durable RFQ workflow snapshots, keyed retries and per-intake operation serialization."""
import fcntl
import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from optidocu.backend.service import ServiceError


def now():
    return datetime.now(timezone.utc).isoformat()


def conflict(message):
    return ServiceError("workflow_conflict", message, 409)


class WorkflowStore:
    def __init__(self, root: Path):
        self.path = root / "a-workflows.sqlite3"
        self.locks = root / "a-workflow-locks"
        self.locks.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workflow(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS command(
                    id TEXT NOT NULL, revision INTEGER NOT NULL, signature TEXT NOT NULL,
                    PRIMARY KEY(id, revision));
                CREATE TABLE IF NOT EXISTS attempt(
                    id TEXT, started TEXT, action TEXT, actor TEXT, status TEXT, trace TEXT);
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=30)

    @contextmanager
    def lock(self, key):
        # A process exit releases this file lock; no database write lock is held during model calls.
        name = hashlib.sha256(key.encode()).hexdigest()
        with (self.locks / name).open("a+b") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield

    def create(self, state):
        with closing(self.connect()) as db, db:
            try:
                db.execute("INSERT INTO workflow VALUES(?,0,?)", (state["intake_id"], json.dumps(state, ensure_ascii=False)))
            except sqlite3.IntegrityError:
                raise conflict("이미 다른 설정으로 시작한 RFQ입니다.") from None
        return state

    def read(self, key):
        with closing(self.connect()) as db:
            row = db.execute("SELECT data FROM workflow WHERE id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def read_all(self):
        with closing(self.connect()) as db:
            return [json.loads(row[0]) for row in db.execute("SELECT data FROM workflow")]

    def intake_scopes(self) -> dict[str, tuple[str, str]]:
        """Read only ownership metadata for RFQs that predate intake scope binding."""
        with closing(self.connect()) as db:
            rows = db.execute("SELECT id, json_extract(data, '$.company'), json_extract(data, '$.division') FROM workflow")
            return {key: (company, division) for key, company, division in rows}

    def mutate(self, key, expected, action, actor, inputs, authorize, run, trace):
        signature = hashlib.sha256(json.dumps([action, actor, inputs], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self.lock(key):
            state = self.read(key)
            if state is None:
                raise ServiceError("workflow_missing", "시작된 A 파이프라인이 없습니다.", 404)
            authorize(state)
            with closing(self.connect()) as db:
                saved = db.execute("SELECT signature FROM command WHERE id=? AND revision=?", (key, expected)).fetchone()
            if saved and saved[0] == signature:
                return state   # Idempotent retry, always with the latest revision for the next command.
            if expected != state["revision"]:
                raise conflict("작업 도중 변경되었습니다. 최신 revision을 확인하세요.")
            started = now()
            try:
                run(state)
                state["revision"] += 1
                state["trace"].extend(trace)
                state["updated_at"] = now()
                state["events"].append({"revision": state["revision"], "action": action, "actor": actor,
                                        "at": state["updated_at"]})
                with closing(self.connect()) as db, db:
                    changed = db.execute("UPDATE workflow SET data=?,revision=? WHERE id=? AND revision=?",
                                         (json.dumps(state, ensure_ascii=False), state["revision"], key, expected))
                    if changed.rowcount != 1:
                        raise conflict("최신 revision으로 다시 시도하세요.")
                    db.execute("INSERT INTO command VALUES(?,?,?)", (key, expected, signature))
            except Exception:
                with closing(self.connect()) as db, db:
                    db.execute("INSERT INTO attempt VALUES(?,?,?,?,?,?)",
                               (key, started, action, actor, "failed", json.dumps(trace)))
                raise
            return state


def directory():
    path = os.getenv("OPTIDOCU_A_DIRECTORY")
    if not path:
        raise ServiceError("directory_missing", "A 파이프라인 조직 설정이 필요합니다.", 503)
    try:
        config = json.loads(Path(path).read_text())
        if not isinstance(config["scopes"], list) or not isinstance(config["actor_tokens"], dict):
            raise ValueError()
        # One entry per company and division keeps role checks consistent across routes.
        pairs = [(row["company"], row["division"]) for row in config["scopes"]]
        if len(set(pairs)) != len(pairs):
            raise ValueError()
        for scope in config["scopes"]:
            owners = scope.get("owners", [])
            if not isinstance(owners, list):
                raise ValueError()
            # Directories using a single owner remain valid alongside the optional list.
            if scope.get("owner") is not None:
                owners = [scope["owner"], *owners]
            if any(not isinstance(actor, str) or not actor.strip() for actor in owners):
                raise ValueError()
            scope["owners"] = owners
        return config
    except (OSError, ValueError, TypeError, KeyError):
        raise ServiceError("directory_invalid", "A 파이프라인 조직 설정을 읽을 수 없습니다.", 503) from None
