"""Explicit local settings. No credentials or .env files are loaded implicitly."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    repository_root: Path
    storage_root: Path
    database_url: str
    max_upload_bytes: int = 10 * 1024 * 1024
    api_token: str | None = None
    # One new RFQ intake: the RFQ itself plus attachments, and their combined bytes.
    max_intake_files: int = 20
    max_intake_bytes: int = 50 * 1024 * 1024
    # Browser origins allowed to call the API from another host or port (a separate frontend server).
    cors_origins: tuple[str, ...] = ()
    ssh_session_db: Path | None = None
    web_dist: Path | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        repo = Path(os.getenv("OPTIDOCU_REPOSITORY_ROOT", Path(__file__).resolve().parents[3])).resolve()
        storage = Path(os.getenv("OPTIDOCU_STORAGE_ROOT", repo / "artifacts/backend")).resolve()
        return cls(
            repository_root=repo,
            storage_root=storage,
            database_url=os.getenv("OPTIDOCU_DATABASE_URL", f"sqlite:///{storage / 'state.sqlite3'}"),
            max_upload_bytes=int(os.getenv("OPTIDOCU_MAX_UPLOAD_BYTES", str(10 * 1024 * 1024))),
            api_token=os.getenv("OPTIDOCU_API_TOKEN") or None,
            max_intake_files=int(os.getenv("OPTIDOCU_MAX_INTAKE_FILES", "20")),
            max_intake_bytes=int(os.getenv("OPTIDOCU_MAX_INTAKE_BYTES", str(50 * 1024 * 1024))),
            ssh_session_db=Path(db) if (db := os.getenv("OPTIDOCU_SSH_SESSION_DB")) else None,
            web_dist=Path(dist) if (dist := os.getenv("OPTIDOCU_WEB_DIST")) else None,
            cors_origins=tuple(o.strip() for o in os.getenv("OPTIDOCU_CORS_ORIGINS", "").split(",") if o.strip()),
        )

    def __post_init__(self) -> None:
        if self.max_upload_bytes < 1:
            raise ValueError("max_upload_bytes must be positive")
        if self.max_intake_files < 1 or self.max_intake_bytes < 1:
            raise ValueError("intake limits must be positive")
