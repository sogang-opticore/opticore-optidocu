"""머리말 읽기(ingestion/header.py) — 세 꼴 · 묶은 칸 · 머리말 없음 · 실제 데이터 전부."""

import json
from collections import Counter
from pathlib import Path

import pytest

from optidocu.ingestion.header import parse_header
from optidocu.ingestion.tables import cells, is_separator

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/synthetic/ingestion"


def lines_of(name):
    return (FIXTURES / name).read_text(encoding="utf-8").split("\n")


def test_line_form():
    h = parse_header(lines_of("line-header.md"))
    assert (h.form, h.end_line, h.title) == ("line", 9, "시험 견적요청서")
    assert h.fields["문서번호"] == "TST-RFQ-01" and h.fields["개정"] == "1.0"
    assert h.fields["요청개정"] == "01"
    assert h.fields["작성·발행"] == "2025-10-01T08:00:00+09:00"
    assert h.fields["효력"] == "시험용 문서 · 승인효력 없음"
    assert h.target == "PRG-T / T-100 A"


def test_table_form():
    h = parse_header(lines_of("table-header.md"))
    assert (h.form, h.end_line) == ("table", 10)
    assert h.fields == {"문서번호": "TST-APP-01", "개정": "1.0", "대상": "T-100 A",
                        "열람 가능": "2025-01-03T16:00:00+09:00", "효력": "2025-01-06T08:30:00+09:00", "문서상태": "발행"}


def test_line_plus_table_form_and_combined_cells():
    h = parse_header(lines_of("mixed-header.md"))
    assert (h.form, h.end_line) == ("mixed", 10)
    assert h.fields["서식번호"] == "T-12"
    assert (h.fields["문서번호"], h.fields["개정"]) == ("TST-EX-01", "01")
    assert (h.fields["요청번호"], h.fields["요청개정"]) == ("REQ-T-0002", "01")
    assert h.fields["효력 종료"] == "2025-05-10T00:00:00+09:00"
    assert "항목" not in h.fields


def test_document_without_number_has_no_header():
    h = parse_header(lines_of("no-header.md"))
    assert (h.form, h.end_line, h.fields, h.title) == ("none", 1, {}, "머리말 없는 메모")


def test_form_header_stops_at_second_heading():
    h = parse_header(lines_of("form.md"))
    assert (h.form, h.end_line) == ("line", 4)
    assert h.fields == {"문서번호": "TST-FORM-01", "개정": "1.0", "대상": "T-100 A"}


def test_repeated_name_keeps_both_values():
    h = parse_header(["# 제목", "", "문서번호: X-1 · 개정: 1", "대상: T-1 A", "대상: T-2 B"])
    assert h.fields["대상"] == "T-1 A · T-2 B"


@pytest.mark.parametrize("row,want", [("| a | b |", ["a", "b"]), ("|  |  |", ["", ""]), ("| a |", ["a"])])
def test_cells(row, want):
    assert cells(row) == want


@pytest.mark.parametrize("row,want", [("| --- | ---: |", True), ("|:---:|", True), ("| a | b |", False)])
def test_separator(row, want):
    assert is_separator(row) is want


def test_every_dataset_markdown_header_is_read():
    paths = set()
    for p in (ROOT / "datasets/automotive-rfq/manifests/packets").glob("*/*.json"):
        paths.update(d["path"] for d in json.loads(p.read_text(encoding="utf-8"))["documents"] if d["path"].endswith(".md"))
    forms = Counter()
    for path in paths:
        h = parse_header((ROOT / path).read_text(encoding="utf-8").split("\n"))
        forms[h.form] += 1
        assert h.form != "none", path
        assert h.fields["문서번호"] and h.fields["개정"], path
    assert sum(forms.values()) == len(paths) == 987
