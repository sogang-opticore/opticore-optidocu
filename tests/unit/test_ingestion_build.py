"""패킷 → 조각 묶음(ingestion/build.py · to_contract.py · __main__.py) — 시험 패킷 · 실행 명령 · 다시 실행해도 같은 바이트."""

import json
from pathlib import Path

from optidocu.contracts.documents import ChunkSet
from optidocu.ingestion.__main__ import main
from optidocu.ingestion.build import build_chunk_set, serialize, source_lines

ROOT = Path(__file__).resolve().parents[2]
DATA = "datasets/automotive-rfq/"
FILES = [
    ("rfqs/T01/rfq.md", "line-header.md", {"effective_from": "2025-10-01T08:10:00+09:00"}),
    ("rfqs/T01/form.md", "form.md", {"effective_until": "2025-12-31T00:00:00+09:00"}),
    ("rfqs/T01/drawing.svg", "drawing.svg", None),
]


def test_chunk_set_from_synthetic_packet(packet_tree):
    root = packet_tree(FILES)
    cs, st = build_chunk_set(root, "T01", "intake")
    assert (cs.packet_id, cs.dataset_version, cs.request_rev) == ("T01-intake", "TEST-DATA-r0", "01")
    assert [d.media for d in cs.documents] == ["markdown", "markdown", "svg"]
    assert [(s.path.rsplit("/", 1)[1], s.reason) for s in cs.skipped] == [("drawing.svg", "svg_drawing")]
    assert cs.failures == []
    assert (st.chunks, st.empty_rows, dict(st.header_forms)) == (10, 1, {"line": 2})
    first = cs.chunks[0]
    assert first.chunk_id == "SCN-T01/TST-DOC-00/1.0#L11"
    assert first.target == "PRG-T / T-100 A" and first.effective_from.isoformat() == "2025-10-01T08:10:00+09:00"
    assert cs.chunks[-1].effective_until.isoformat() == "2025-12-31T00:00:00+09:00"


def test_bad_document_becomes_failure_not_document(packet_tree):
    root = packet_tree(FILES)
    (root / DATA / "rfqs/T01/form.md").write_text("# 바뀐 양식\n", encoding="utf-8")
    cs, st = build_chunk_set(root, "T01", "intake")
    assert [(f.reason, f.doc.doc_id) for f in cs.failures] == [("sha_mismatch", "TST-DOC-01")]
    assert "SCN-T01/TST-DOC-01/1.0" not in {d.doc.key for d in cs.documents}
    assert dict(st.failures) == {"sha_mismatch": 1}


def test_serialized_chunk_set_round_trips_and_is_stable(packet_tree):
    root = packet_tree(FILES)
    a = serialize(build_chunk_set(root, "T01", "intake")[0])
    b = serialize(build_chunk_set(root, "T01", "intake")[0])
    assert a == b and a.endswith(b"\n")
    assert ChunkSet.model_validate_json(a) == build_chunk_set(root, "T01", "intake")[0]


def test_chunk_locator_leads_back_to_source_lines(packet_tree):
    root = packet_tree(FILES)
    cs, _ = build_chunk_set(root, "T01", "intake")
    meta = {d.doc.key: d for d in cs.documents}
    item = next(c for c in cs.chunks if c.locator.start != c.locator.end)
    assert source_lines(root, meta[item.doc.key], item.locator) == ["- 납기는 확약이 아니다.", "  출하 일정은 별도 회신으로 정한다."]


def test_cli_writes_then_checks(packet_tree, tmp_path, capsys):
    root = packet_tree(FILES)
    out = tmp_path / "out"
    assert main(["T01", "intake", "--root", str(root), "--out", str(out)]) == 0
    written = json.loads((out / "T01-intake.json").read_text(encoding="utf-8"))
    assert written["contract_version"] == "0.2" and written["contract_type"] == "chunk_set" and len(written["chunks"]) == 10
    assert main(["T01", "intake", "--root", str(root), "--out", str(out), "--check"]) == 0
    (out / "T01-intake.json").write_bytes(b"{}\n")
    # 다름은 3 — 실패 문서(1)와 가른다(팀원 리뷰 2026-11-16 1.1.2 ④ · 그 전에는 둘 다 1)
    assert main(["T01", "intake", "--root", str(root), "--out", str(out), "--check"]) == 3
    assert "1 / 1" not in capsys.readouterr().out.splitlines()[-1]


def test_cli_rejects_bad_arguments_and_bad_packets(packet_tree, tmp_path):
    root = packet_tree(FILES, packet_docs=[])
    assert main(["--root", str(root)]) == 2
    assert main(["T01", "--root", str(root)]) == 2
    assert main(["T01", "intake", "--root", str(root), "--out", str(tmp_path / "o")]) == 2


def test_cli_exit_one_when_a_document_fails(packet_tree, tmp_path):
    root = packet_tree(FILES)
    (root / DATA / "rfqs/T01/rfq.md").unlink()
    assert main(["T01", "intake", "--root", str(root), "--out", str(tmp_path / "o")]) == 1


def test_d01_intake_twice_gives_the_same_bytes():
    a = serialize(build_chunk_set(ROOT, "D01", "intake")[0])
    b = serialize(build_chunk_set(ROOT, "D01", "intake")[0])
    assert a == b


AMBIGUOUS = """# 시험 견적
문서번호: TST-Q-01 · 개정: 01

| 항목 | 내용 |
| --- | --- |
| 효력 시작 | 2025-01-01T00:00:00+09:00 |
| 단가 | 310원/개 |
""".encode("utf-8")


def test_ambiguous_header_table_stays_in_body_with_a_diagnostic(packet_tree):
    """팀원 리뷰 1.1.2 ① — 모호하면 원문 표를 본문(조각)에 두고 진단을 남긴다."""
    root = packet_tree([("rfqs/T01/q.md", AMBIGUOUS, None)])
    cs, st = build_chunk_set(root, "T01", "intake")
    assert [(c.locator.start, c.text) for c in cs.chunks] == [
        (6, "항목: 효력 시작 · 내용: 2025-01-01T00:00:00+09:00"), (7, "항목: 단가 · 내용: 310원/개")]
    assert [(d.code, str(d.locator), d.doc.doc_id) for d in cs.diagnostics] == [("header_table_in_body", "L4-L7", "TST-DOC-00")]
    assert dict(st.diagnostics) == {"header_table_in_body": 1}
    assert b'"diagnostics"' in serialize(cs)


def test_empty_diagnostics_are_not_written(packet_tree):
    """새 칸(diagnostics)은 비면 JSON 에 쓰지 않는다 — 리뷰 반영 전 결과와 바이트가 같다."""
    root = packet_tree(FILES)
    cs, _ = build_chunk_set(root, "T01", "intake")
    data = serialize(cs)
    assert cs.diagnostics == [] and b'"diagnostics"' not in data
    assert ChunkSet.model_validate_json(data) == cs


def test_combined_field_supplement_and_odd_rows_build_without_error(packet_tree):
    """팀원 리뷰 1.1.2 ② — 묶은 칸 뒤 보충 설명(KeyError 재현) · 칸 수가 다른 행 · 이름이 다른 머리말도 패킷이 끝까지 지어진다."""
    supplement = "# 시험\n\n문서번호·개정: TST-1 / 01 · 보충 설명\n\n| 구분 | 값 |\n| --- | --- |\n| 조건 | A | B |\n".encode("utf-8")
    renamed = "# 메모\n\n문서 번호: TST-4 · 개정: 01\n\n본문.\n".encode("utf-8")
    root = packet_tree([("rfqs/T01/a.md", supplement, None), ("rfqs/T01/b.md", renamed, None)])
    cs, st = build_chunk_set(root, "T01", "intake")
    assert [m.header_form for m in cs.documents] == ["line", "none"]
    assert cs.documents[0].header["개정"] == "01 · 보충 설명"
    assert [(c.doc.doc_id, str(c.locator)) for c in cs.chunks] == [
        ("TST-DOC-00", "L7"), ("TST-DOC-01", "L3"), ("TST-DOC-01", "L5")]
    assert [(d.code, str(d.locator)) for d in cs.diagnostics] == [("table_cell_count", "L7")]
    assert dict(st.diagnostics) == {"table_cell_count": 1}


def test_oversize_chunks_become_diagnostics_and_summary_counts(packet_tree, tmp_path):
    """팀원 리뷰 1.1.2 ③ — 넘친 조각을 세어 요약에 · 위치를 조각 묶음의 진단에 남긴다."""
    root = packet_tree([("rfqs/T01/long.md", "long-paragraph.md", None)])
    cs, st = build_chunk_set(root, "T01", "intake")
    assert [(d.code, str(d.locator)) for d in cs.diagnostics] == [("oversize_chunk", "L12")]
    assert (st.oversize_lines, st.oversize_rows, st.oversize_items) == (1, 0, 0)
    out = tmp_path / "out"
    main(["--all", "--root", str(root), "--out", str(out)])
    row = json.loads((out / "summary.json").read_text(encoding="utf-8"))["rows"][0]
    assert (row["oversize_lines"], row["oversize_rows"], row["oversize_items"], row["diagnostics"]) == (
        1, 0, 0, {"oversize_chunk": 1})


# ── 팀원 리뷰(2026-11-16) 1.1.2 ④ — 처리 성공과 재현 일치를 다른 종료 코드로 · 여는 중 OSError 는 문서별 실패
def test_check_keeps_reporting_failed_documents(packet_tree, tmp_path, capsys):
    """리뷰 재현 — 파일 하나를 뺀 입력은 처음 1 이었고 같은 결과를 다시 잰 --check 는 0 이었다. 이제 --check 도 1."""
    root = packet_tree(FILES)
    (root / DATA / "rfqs/T01/rfq.md").unlink()
    out = tmp_path / "o"
    assert main(["T01", "intake", "--root", str(root), "--out", str(out)]) == 1
    assert main(["T01", "intake", "--root", str(root), "--out", str(out), "--check"]) == 1
    assert "실패 문서 1" in capsys.readouterr().out.splitlines()[-1]
    (out / "T01-intake.json").write_bytes(b"{}\n")
    assert main(["T01", "intake", "--root", str(root), "--out", str(out), "--check"]) == 4     # 다르고 실패도 있다


def test_os_error_while_reading_is_a_document_failure(packet_tree, tmp_path, monkeypatch):
    root = packet_tree(FILES)
    target = root / DATA / "rfqs/T01/form.md"
    real = Path.read_bytes

    def flaky(self):
        if self == target:
            raise PermissionError(13, "Permission denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", flaky)
    cs, st = build_chunk_set(root, "T01", "intake")
    assert [(f.reason, f.doc.doc_id) for f in cs.failures] == [("read_error", "TST-DOC-01")]
    assert "PermissionError" in cs.failures[0].detail
    assert [d.doc.doc_id for d in cs.documents] == ["TST-DOC-00", "TST-DOC-02"]       # 나머지 문서는 처리한다
    assert dict(st.failures) == {"read_error": 1}
    assert main(["T01", "intake", "--root", str(root), "--out", str(tmp_path / "o")]) == 1
