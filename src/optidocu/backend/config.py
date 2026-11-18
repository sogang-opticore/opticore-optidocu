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
        )

    def __post_init__(self) -> None:
        if self.max_upload_bytes < 1:
            raise ValueError("max_upload_bytes must be positive")
