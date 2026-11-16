"""패킷 읽기(ingestion/packet.py) — 허용목록 대조 · 지문 대조 · 입력 제외 경로를 열지 않는가."""

from dataclasses import replace
from pathlib import Path

import pytest

from optidocu.ingestion.packet import (
    PacketError,
    excluded_reason,
    list_packets,
    load_documents,
    read_packet,
)

ROOT = Path(__file__).resolve().parents[2]
DATA = "datasets/automotive-rfq/"
FILES = [("rfqs/T01/rfq.md", "line-header.md", None), ("rfqs/T01/drawing.svg", "drawing.svg", None)]


def test_reads_packet_and_takes_dataset_version_from_allowlist(packet_tree):
    root = packet_tree(FILES)
    p = read_packet(root, "T01", "intake")
    assert (p.packet_id, p.dataset_version, p.stage, p.request_rev) == ("T01-intake", "TEST-DATA-r0", "intake", "01")
    assert [e.key for e in p.entries] == ["SCN-T01/TST-DOC-00/1.0", "SCN-T01/TST-DOC-01/1.0"]
    assert len(p.sha256) == 64


def test_loads_markdown_and_svg_and_records_opened_paths(packet_tree):
    root = packet_tree(FILES)
    loaded, problems, opened = load_documents(root, read_packet(root, "T01", "intake"))
    assert problems == []
    assert [d.media for d in loaded] == ["markdown", "svg"]
    assert loaded[0].text.startswith("# 시험 견적요청서")
    assert loaded[1].text is None
    assert opened == [DATA + "rfqs/T01/rfq.md", DATA + "rfqs/T01/drawing.svg"]


def test_allowlist_must_match_packet(packet_tree):
    root = packet_tree(FILES, packet_docs=[])
    with pytest.raises(PacketError, match="문서 목록"):
        read_packet(root, "T01", "intake")


def test_allowlist_head_must_match_packet(packet_tree):
    root = packet_tree(FILES, allow_extra={"request_rev": "02"})
    with pytest.raises(PacketError, match="머리 칸"):
        read_packet(root, "T01", "intake")


def test_allowlist_fingerprint_must_match(packet_tree):
    root = packet_tree(FILES)
    allow = root / DATA / "manifests/runtime-inputs/T01/intake.json"
    allow.write_bytes(allow.read_bytes().replace(b"TEST-DATA-r0", b"TEST-DATA-r9"))
    with pytest.raises(PacketError, match="지문"):
        read_packet(root, "T01", "intake")


def test_duplicate_document_key_stops_the_packet(packet_tree):
    root = packet_tree([("rfqs/T01/a.md", "line-header.md", {"doc_id": "TST-SAME"}),
                        ("rfqs/T01/b.md", "table-header.md", {"doc_id": "TST-SAME"})])
    with pytest.raises(PacketError, match="겹친다"):
        read_packet(root, "T01", "intake")


def test_sha_mismatch_and_missing_file_become_problems(packet_tree):
    root = packet_tree(FILES + [("rfqs/T01/gone.md", "no-header.md", None)])
    (root / DATA / "rfqs/T01/rfq.md").write_text("# 바뀐 파일\n", encoding="utf-8")
    (root / DATA / "rfqs/T01/gone.md").unlink()
    loaded, problems, _ = load_documents(root, read_packet(root, "T01", "intake"))
    assert [(p.entry.path.rsplit("/", 1)[1], p.reason) for p in problems] == [("rfq.md", "sha_mismatch"), ("gone.md", "not_found")]
    assert [d.entry.path.rsplit("/", 1)[1] for d in loaded] == ["drawing.svg"]


def test_excluded_paths_are_never_opened(packet_tree):
    root = packet_tree(FILES + [("evaluation/D01/answer.md", "no-header.md", None),
                                ("authoring/cases/D01.md", "no-header.md", None),
                                ("manifests/file-inventory.json", b"{}", None),
                                ("company-a/README.md", "no-header.md", None)])
    loaded, problems, opened = load_documents(root, read_packet(root, "T01", "intake"))
    assert [p.reason for p in problems] == ["excluded_path"] * 4
    assert len(loaded) == 2
    assert not any(excluded_reason(path) for path in opened)


@pytest.mark.parametrize("path", [DATA + "../../etc/passwd", "/etc/passwd", "rfqs/T01/rfq.md", DATA + "rfqs\\T01\\rfq.md"])
def test_paths_outside_the_dataset_are_rejected(packet_tree, path):
    root = packet_tree(FILES)
    p = read_packet(root, "T01", "intake")
    p = replace(p, entries=(replace(p.entries[0], path=path),))
    _, problems, opened = load_documents(root, p)
    assert [x.reason for x in problems] == ["bad_path"] and opened == []


def test_unknown_extension_is_unsupported(packet_tree):
    root = packet_tree([("rfqs/T01/sheet.xlsx", b"PK\x03\x04", None)])
    _, problems, opened = load_documents(root, read_packet(root, "T01", "intake"))
    assert [x.reason for x in problems] == ["unsupported_format"] and opened == []


def test_every_dataset_packet_loads_without_problems():
    packets = list_packets(ROOT)
    assert len(packets) == 72
    assert packets[:3] == [("D01", "intake"), ("D01", "collection"), ("D01", "pre_submission")]
    seen = set()
    for case, stage in packets:
        p = read_packet(ROOT, case, stage)
        assert p.dataset_version == "AUTO-RFQ-2026-11-05-r1"
        loaded, problems, opened = load_documents(ROOT, p)
        assert problems == [], (case, stage, problems[:2])
        assert len(opened) == len(p.entries) == len(loaded)
        assert not any(excluded_reason(path) for path in opened)
        seen.update(opened)
    assert len(seen) == 1009


# ── 팀원 리뷰(2026-11-16) 1.1.2 ④ — 문서를 여는 중의 OSError 는 그 문서의 실패 · 패킷을 읽지 못하면 패킷 오류
def _raise_for(monkeypatch, target, method="read_bytes"):
    real = getattr(Path, method)

    def flaky(self, *a, **kw):
        if self == target:
            raise OSError(5, "Input/output error")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, method, flaky)


@pytest.mark.parametrize("method", ["read_bytes", "is_file"])
def test_os_error_on_a_document_is_a_problem_not_a_crash(packet_tree, monkeypatch, method):
    root = packet_tree(FILES + [("rfqs/T01/more.md", "no-header.md", None)])
    p = read_packet(root, "T01", "intake")
    _raise_for(monkeypatch, root / DATA / "rfqs/T01/rfq.md", method)
    loaded, problems, _ = load_documents(root, p)
    assert [(x.entry.path.rsplit("/", 1)[1], x.reason) for x in problems] == [("rfq.md", "read_error")]
    assert "OSError" in problems[0].detail and len(loaded) == 2


def test_os_error_on_the_packet_file_is_a_packet_error(packet_tree, monkeypatch):
    root = packet_tree(FILES)
    _raise_for(monkeypatch, root / DATA / "manifests/packets/T01/intake.json")
    with pytest.raises(PacketError, match="읽지 못했다"):
        read_packet(root, "T01", "intake")
