"""본문 분할 · 표 처리(ingestion/splitter.py · tables.py · links.py) — 시험 문서로 조각 경계 · 줄 범위 · 머리행을 잰다."""

from pathlib import Path

import pytest

from optidocu.ingestion.header import parse_header
from optidocu.ingestion.links import resolve, strip_links
from optidocu.ingestion.splitter import MAX_CHARS, split_body
from optidocu.ingestion.tables import row_text

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/synthetic/ingestion"
DOC = "datasets/automotive-rfq/rfqs/T01/rfq.md"


def split(name, max_chars=MAX_CHARS):
    lines = (FIXTURES / name).read_text(encoding="utf-8").split("\n")
    return split_body(lines, parse_header(lines).end_line, DOC, max_chars)


def brief(pieces):
    return [(p.kind, p.start, p.end, p.section) for p in pieces]


def test_line_header_document_pieces():
    pieces, stats = split("line-header.md")
    assert brief(pieces) == [
        ("paragraph", 11, 11, ()),
        ("table_row", 17, 17, ("요청 품목",)),
        ("table_row", 18, 18, ("요청 품목",)),
        ("list_item", 22, 22, ("조건",)),
        ("list_item", 23, 24, ("조건",)),
        ("list_item", 25, 25, ("조건",)),
        ("list_item", 26, 26, ("조건",)),
    ]
    assert stats.kinds == {"paragraph": 1, "list_item": 4, "table_row": 2}


def test_paragraph_keeps_link_label_and_moves_target_to_refs():
    p = split("line-header.md")[0][0]
    assert p.text == "발행 구분: 신규. 참고 도면은 DWG-T-100/A이다."
    assert p.refs == ("datasets/automotive-rfq/rfqs/drawings/T-100-A.md",)


def test_table_rows_carry_header_and_keep_identifiers():
    rows = [p for p in split("line-header.md")[0] if p.kind == "table_row"]
    assert rows[0].table_header == ("요청행", "품번·도면", "수량")
    assert rows[0].text == "요청행: L01 · 품번·도면: T-100 / DWG-T-100 A · 수량: 1,000개"
    assert rows[1].text == "요청행: L02 · 품번·도면: T-200 / DWG-T-200/B · 수량: 500개"
    assert rows[1].refs == ("datasets/automotive-rfq/rfqs/drawings/T-200-B.md",)


def test_list_items_drop_marker_and_keep_continuation_lines():
    items = [p for p in split("line-header.md")[0] if p.kind == "list_item"]
    assert [p.text for p in items] == ["통화는 KRW 다.", "납기는 확약이 아니다.\n출하 일정은 별도 회신으로 정한다.",
                                       "첫 회신은 접수 뒤 3일 안에 한다.", "보완 요청은 같은 사례의 개정으로 남긴다."]


def test_multi_line_paragraph_is_one_piece():
    pieces, _ = split("table-header.md")
    assert brief(pieces) == [("paragraph", 14, 15, ("승인 대상과 결정",))]
    assert pieces[0].text == "승인 대상은 T-100 A 의 시제품 1로트다.\n승인 범위 밖의 수량은 다시 승인받는다."


def test_mixed_header_body_table():
    pieces, _ = split("mixed-header.md")
    assert [(p.start, p.text) for p in pieces] == [(16, "구분: 품번 · 값: T-300"), (17, "구분: 수량 · 값: 200개")]


def test_form_second_heading_blank_cells_and_empty_row():
    pieces, stats = split("form.md")
    assert brief(pieces) == [("paragraph", 8, 8, ("지정 견적표",)),
                             ("table_row", 14, 14, ("지정 견적표", "문서 정보")),
                             ("table_row", 15, 15, ("지정 견적표", "문서 정보"))]
    assert [p.text for p in pieces[1:]] == ["항목: 문서번호 · 내용:", "항목: 견적일 · 내용:"]
    assert stats.empty_rows == 1


def test_no_header_body_starts_after_title():
    pieces, _ = split("no-header.md")
    assert brief(pieces) == [("paragraph", 3, 4, ())]


def test_long_paragraph_splits_at_line_boundaries_only():
    pieces, stats = split("long-paragraph.md")
    assert brief(pieces) == [("paragraph", 7, 8, ("본문",)), ("paragraph", 9, 10, ("본문",)), ("paragraph", 12, 12, ("본문",))]
    assert all(len(p.text) <= MAX_CHARS for p in pieces[:2])
    assert len(pieces[2].text) > MAX_CHARS
    assert (stats.split_paragraphs, stats.oversize_lines) == (1, 1)


def test_smaller_limit_gives_one_line_pieces():
    pieces, _ = split("long-paragraph.md", max_chars=300)
    assert [(p.start, p.end) for p in pieces] == [(7, 7), (8, 8), (9, 9), (10, 10), (12, 12)]


def test_heading_levels_build_a_path():
    lines = ["# 제목", "", "문서번호: X · 개정: 1", "", "## 가", "문단 하나", "### 나", "문단 둘", "## 다", "문단 셋"]
    pieces, _ = split_body(lines, parse_header(lines).end_line, DOC)
    assert [(p.start, p.section) for p in pieces] == [(6, ("가",)), (8, ("가", "나")), (10, ("다",))]


def test_table_without_separator_falls_back_to_paragraph():
    lines = ["# 제목", "", "문서번호: X · 개정: 1", "", "| a | b |", "| c | d |"]
    pieces, stats = split_body(lines, parse_header(lines).end_line, DOC)
    assert brief(pieces) == [("paragraph", 5, 6, ())] and stats.unseparated_tables == 1


@pytest.mark.parametrize("header,values,want", [
    (["a", "b"], ["1", "2"], "a: 1 · b: 2"),
    (["a", "b"], ["1", ""], "a: 1 · b:"),
    (["a"], ["1", "2"], "a: 1 · 2"),
    (["", "b"], ["1", "2"], "1 · b: 2"),
])
def test_row_text(header, values, want):
    assert row_text(header, values) == want


def test_links():
    assert strip_links("[A/1](../x/A.md)와 ![그림](B.svg)") == ("A/1와 그림", ["../x/A.md", "B.svg"])
    assert resolve("datasets/automotive-rfq/histories/H01/a.md", "../../company-a/r.md") == "datasets/automotive-rfq/company-a/r.md"
    assert resolve("datasets/automotive-rfq/a.md", "b.md#L3") == "datasets/automotive-rfq/b.md#L3"
    assert resolve("datasets/automotive-rfq/a.md", "https://example.com/x") == "https://example.com/x"


# ── 팀원 리뷰(2026-11-16) 1.1.2 ② — 칸 안 `\|` · 칸 수가 머리행과 다른 행 · 머리말 없는 문서의 본문
def test_escaped_pipe_in_a_body_row_is_one_cell():
    lines = ["# 표", "", "| 구분 | 값 |", "| --- | --- |", r"| 조건 | A \| B |"]
    pieces, stats = split_body(lines, 1, DOC)
    assert [p.text for p in pieces] == ["구분: 조건 · 값: A | B"] and stats.notes == []


def test_row_with_a_different_cell_count_keeps_every_cell_and_is_noted():
    lines = ["# 표", "", "| 구분 | 값 |", "| --- | --- |", "| 조건 | A | B |", "| 수량 |"]
    pieces, stats = split_body(lines, 1, DOC)
    assert [p.text for p in pieces] == ["구분: 조건 · 값: A · B", "구분: 수량 · 값:"]
    assert [(code, start) for code, start, _, _ in stats.notes] == [("table_cell_count", 5), ("table_cell_count", 6)]


@pytest.mark.parametrize("lines,want", [
    (["비고: 제목도 머리말도 없다.", "둘째 줄."], [("paragraph", 1, 2)]),
    (["# 메모", "", "문서 번호: TST-4 · 개정: 01", "", "본문."], [("paragraph", 3, 3), ("paragraph", 5, 5)]),
    (["# 메모", "", "| 구분 | 값 |", "| --- | --- |", "| 문서번호 | TST-5 |", "", "본문."], [("table_row", 5, 5), ("paragraph", 7, 7)]),
])
def test_body_is_kept_when_no_header_is_recognised(lines, want):
    pieces, _ = split_body(lines, parse_header(lines).end_line, DOC)
    assert [(p.kind, p.start, p.end) for p in pieces] == want


# ── 팀원 리뷰(2026-11-16) 1.1.2 ③ — 상한을 넘는 긴 줄 · 표 행 · 목록은 자르지 않고 세고 진단으로 남긴다
def test_oversize_line_row_and_item_are_kept_whole_counted_and_noted():
    long = "가" * 900
    lines = ["# 긴 조각", "", f"한 줄 문단 {long}", "", "| 이름 | 값 |", "| --- | --- |", f"| 긴 칸 | {long} |",
             "| 짧은 칸 | 1 |", "", f"- 긴 항목 {long[:500]}", f"  이어지는 줄 {long[:500]}", "- 짧은 항목"]
    pieces, st = split_body(lines, 1, DOC, max_chars=800)
    assert [(p.kind, p.start, p.end) for p in pieces] == [
        ("paragraph", 3, 3), ("table_row", 7, 7), ("table_row", 8, 8), ("list_item", 10, 11), ("list_item", 12, 12)]
    assert pieces[0].text == f"한 줄 문단 {long}"                                    # 원문 블록은 자르지 않는다
    assert (st.oversize_lines, st.oversize_rows, st.oversize_items) == (1, 1, 1)
    assert [(code, start, end) for code, start, end, _ in st.notes] == [
        ("oversize_chunk", 3, 3), ("oversize_chunk", 7, 7), ("oversize_chunk", 10, 11)]
    assert "상한 800자" in st.notes[1][3] and st.notes[1][3].startswith("table_row 9")
    assert len({(p.start, p.end) for p in pieces}) == len(pieces)                     # 조각 ID(줄 범위)는 겹치지 않는다
