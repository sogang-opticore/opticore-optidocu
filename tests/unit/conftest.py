"""문서 처리 테스트의 공용 도구 — 시험 문서로 데이터셋과 같은 꼴의 패킷 · 허용목록을 임시 폴더에 짓는다."""

import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/synthetic/ingestion"
DATA = "datasets/automotive-rfq/"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def build_packet(base: Path, files, *, case="T01", stage="intake", packet_docs=None, allow_extra=None, world="SCN-T01"):
    """files = [(데이터셋 안 경로, 시험 문서 이름 또는 바이트, 패킷 칸 덮어쓰기)] → 저장소 뿌리 Path.

    packet_docs 를 주면 패킷의 문서 목록만 그것으로 바꾼다(허용목록과 다르게 만들 때). world 는 요청 세계(SCN-<사례>).
    """
    root = base / "repo"
    docs = []
    for i, (rel, content, extra) in enumerate(files):
        data = content if isinstance(content, bytes) else (FIXTURES / content).read_bytes()
        _write(root / DATA / rel, data)
        doc = {"world_id": world, "doc_id": f"TST-DOC-{i:02d}", "doc_revision": "1.0", "path": DATA + rel,
               "sha256": _sha(data), "available_at": "2025-10-01T08:00:00+09:00",
               "effective_from": None, "effective_until": None}
        doc.update(extra or {})
        docs.append(doc)
    head = {"world_id": world, "request_id": "REQ-T-0001", "request_rev": "01", "stage": stage,
            "as_of": "2025-10-01T09:00:00+09:00"}
    allow = {"schema_version": "FORMS-LINK-1.1", "dataset_version": "TEST-DATA-r0", **head,
             "registry": {"path": DATA + "manifests/document-registry.json", "sha256": "0" * 64}, "documents": docs}
    allow.update(allow_extra or {})
    allow_rel = f"{DATA}manifests/runtime-inputs/{case}/{stage}.json"
    allow_raw = json.dumps(allow, ensure_ascii=False, indent=2).encode("utf-8")
    _write(root / allow_rel, allow_raw)
    packet = {"packet_id": f"{case}-{stage}", "purpose": "test", **head, "task": "test",
              "read_rule": "Read only documents explicitly listed in this packet.",
              "source_allowlist": {"path": allow_rel, "sha256": _sha(allow_raw), "bytes": len(allow_raw)},
              "documents": docs if packet_docs is None else packet_docs}
    _write(root / f"{DATA}manifests/packets/{case}/{stage}.json",
           json.dumps(packet, ensure_ascii=False, indent=2).encode("utf-8"))
    return root


@pytest.fixture
def packet_tree(tmp_path):
    return lambda files, **kw: build_packet(tmp_path, files, **kw)
