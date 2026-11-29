"""검색 조각 벡터 저장 — 같은 글은 한 번만 임베딩하고 다음부터는 꺼내 쓴다.

현재 RFQ 의 검색 조각은 질문 때 만들어진다(크기 · 겹침 파라미터에 따라 달라진다). 조각 글의 해시를 열쇠로 벡터를
`OPTIDOCU_STORAGE_ROOT/b-qa-vectors.sqlite3` 에 두어, RFQ 마다 첫 질문에서만 임베딩하고 그 뒤로는 바로 불러온다.
열쇠에 임베딩 모델의 서명이 들어 있어 모델을 바꾸면 저절로 새로 만든다. 과거 업무 이력을 다시 묶은 검색 조각도 같은 자리를 쓴다.
"""
from __future__ import annotations

import hashlib
import sqlite3
from array import array
from contextlib import closing
from pathlib import Path


class VectorCache:
    def __init__(self, path: Path | str | None, embedder):
        """path 가 None 이면 저장하지 않고 매번 임베딩한다(시험 · 한 번 쓰는 실험)."""
        self.path = Path(path) if path is not None else None
        self.embedder = embedder
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self._connect()) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("""CREATE TABLE IF NOT EXISTS vector (
                    model TEXT NOT NULL, digest TEXT NOT NULL, vector BLOB NOT NULL, PRIMARY KEY(model, digest))""")

    def _connect(self):
        return sqlite3.connect(self.path, timeout=45)

    def encode(self, texts: list[str]) -> tuple[list[list[float]], int]:
        """(글마다 벡터, 이번에 새로 임베딩한 수)."""
        if not texts:
            return [], 0
        if self.path is None:
            return self.embedder.encode(texts), len(set(texts))
        model = self.embedder.signature
        digests = [hashlib.sha256(text.encode()).hexdigest() for text in texts]
        found: dict[str, list[float]] = {}
        with closing(self._connect()) as db:
            wanted = sorted(set(digests))
            for start in range(0, len(wanted), 500):
                part = wanted[start:start + 500]
                marks = ",".join("?" * len(part))
                for digest, blob in db.execute(
                        f"SELECT digest, vector FROM vector WHERE model=? AND digest IN ({marks})", (model, *part)):
                    found[digest] = array("f", blob).tolist()
        missing = {d: t for d, t in zip(digests, texts) if d not in found}
        if missing:
            vectors = self.embedder.encode(list(missing.values()))
            rows = []
            for digest, vector in zip(missing, vectors, strict=True):
                found[digest] = array("f", vector).tolist()
                rows.append((model, digest, array("f", vector).tobytes()))
            with closing(self._connect()) as db, db:
                db.executemany("INSERT OR REPLACE INTO vector VALUES (?,?,?)", rows)
        return [found[d] for d in digests], len(missing)
