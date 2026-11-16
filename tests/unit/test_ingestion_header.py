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


# ── 팀원 리뷰(2026-11-16) 1.1.2 ① — 본문 표를 머리말로 흡수하지 않는다
H21_Q = ROOT / "datasets/automotive-rfq/histories/H21/H21-Q.md"


def test_h21_quote_table_is_body_not_header():
    """회귀 사례 고정 — 예상 범위는 파서(header_end_line)와 따로, 원문을 보고 손으로 적었다:
    머리말 = L3–L11(줄 꼴) · L12 빈 줄 · 본문 표 = L13 머리행 · L14 구분 행 · L15–L23 행 · L25 문단."""
    lines = H21_Q.read_text(encoding="utf-8").split("\n")[:-1]
    assert lines[16].startswith("| 단가/로트금액 | 310원/개,")          # L17 — 리뷰가 짚은 가격 행
    h = parse_header(lines)
    assert (h.form, h.end_line) == ("line", 11)
    assert h.fields["문서번호"] == "QTE-REQ-B-2025-0021" and h.fields["개정"] == "01"
    assert not {"견적번호", "단가/로트금액", "유효"} & set(h.fields)
    assert h.notes == ()                                                 # 머리말 이름이 섞이지 않은 본문 표 — 모호하지 않다


def test_body_table_with_header_names_but_no_identity_is_ambiguous():
    lines = ["# 시험 견적", "", "문서번호: TST-Q-01 · 개정: 01", "대상: T-100 A", "",
             "| 항목 | 내용 |", "| --- | --- |", "| 효력 시작 | 2025-01-01T00:00:00+09:00 |", "| 단가 | 310원/개 |"]
    h = parse_header(lines)
    assert (h.form, h.end_line) == ("line", 4) and "효력 시작" not in h.fields
    assert [(code, start, end) for code, start, end, _ in h.notes] == [("header_table_in_body", 6, 9)]
    assert "효력 시작" in h.notes[0][3]


def test_header_table_with_identity_after_line_header_is_still_header():
    lines = ["# 시험", "", "서식번호: T-12 · 서식개정: 1.0", "", "| 항목 | 내용 |", "| --- | --- |",
             "| 문서번호·개정 | TST-EX-01 / 01 |", "| 대상 | T-100 A |", "", "본문"]
    h = parse_header(lines)
    assert (h.form, h.end_line, h.fields["문서번호"], h.fields["대상"]) == ("mixed", 8, "TST-EX-01", "T-100 A")
    assert h.notes == ()


# ── 팀원 리뷰(2026-11-16) 1.1.2 ② — 칸 안 `\|` · 묶은 칸 뒤 보충 설명 · 머리말 없음 · 이름이 다른 머리말
@pytest.mark.parametrize("row,want", [
    (r"| A \| B | C |", ["A | B", "C"]),
    (r"| `a \| b` | c |", ["`a | b`", "c"]),      # GFM — 인라인 코드 안에서도 escape 만 받는다
    (r"| x \|", ["x |"]),                          # 끝의 `\|` 는 닫는 `|` 가 아니다
    ("| a | b |", ["a", "b"]),
])
def test_escaped_pipe_stays_inside_the_cell(row, want):
    assert cells(row) == want


def test_supplement_after_a_combined_field_does_not_raise():
    """리뷰 재현 — `문서번호·개정: a / b · 보충 설명` 이 KeyError 를 냈다. 이어지는 값을 먼저 모은 뒤 둘로 푼다."""
    h = parse_header(["# 제목", "", "문서번호·개정: TST-1 / 01 · 보충 설명 · 대상: T-1 A", "", "본문"])
    assert (h.form, h.end_line) == ("line", 3)
    assert (h.fields["문서번호"], h.fields["개정"], h.fields["대상"]) == ("TST-1", "01 · 보충 설명", "T-1 A")
    h = parse_header(["# 제목", "", "| 항목 | 내용 |", "| --- | --- |", "| 문서번호·개정 | TST-2 / 02 |", "|  | 보충 설명 |"])
    assert (h.fields["문서번호"], h.fields["개정"]) == ("TST-2", "02 · 보충 설명")


def test_header_table_row_with_extra_cells_is_kept_with_a_note():
    h = parse_header(["# 제목", "", "| 항목 | 내용 |", "| --- | --- |", "| 문서번호 | TST-3 |", "| 대상 | T-1 A | 비고 |"])
    assert (h.form, h.fields["대상"]) == ("table", "T-1 A | 비고")
    assert [(code, start) for code, start, _, _ in h.notes] == [("table_cell_count", 6)]


@pytest.mark.parametrize("lines", [
    ["비고: 제목도 머리말도 없다.", "둘째 줄."],                                       # 제목 · 머리말 없음
    ["# 메모", "", "문서 번호: TST-4 · 개정: 01", "", "본문."],                            # 이름이 다른 머리말(`문서 번호`)
    ["# 메모", "", "| 구분 | 값 |", "| --- | --- |", "| 문서번호 | TST-5 |", "", "본문."],   # 다른 머리행의 표
])
def test_documents_without_a_recognised_header_keep_their_body(lines):
    h = parse_header(lines)
    assert (h.form, h.fields, h.notes) == ("none", {}, ())
    assert h.end_line == (1 if lines[0].startswith("# ") else 0)   # 제목 다음 줄부터 모두 본문
