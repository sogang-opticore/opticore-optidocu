"""PDF · Excel → Markdown 변환본(1.1.3) — 줄마다 원본 위치(쪽 · 셀)가 붙고, 기존 분할기가 읽는 꼴인가."""

import datetime as dt

import pytest

from optidocu.ingestion import convert
from optidocu.ingestion.convert import _paragraph_line, render_pdf, render_xlsx
from optidocu.ingestion.splitter import split_body

pytest.importorskip("pdfplumber")
pytest.importorskip("openpyxl")

REQUIREMENTS = [["요구번호", "분야", "요구"], ["R01", "형상", "DWG-B-MP120/A 유지"], ["R02", "포장", "50개/상자 | VCI"]]


def located(rendered, needle):
    index = next(i for i, line in enumerate(rendered.lines) if needle in line)
    return rendered.lines[index], rendered.origins[index]


def test_pdf_paragraphs_tables_and_pages_keep_their_page_and_box(make_pdf):
    rendered = render_pdf(make_pdf(("p", "고객 B 견적요청서"), ("gap",), ("p", "견적 유효기간을 명시하십시오."),
                                   ("table", REQUIREMENTS), ("page",), ("p", "둘째 쪽 본문입니다.")))
    assert rendered.units == ["p1", "p2"]
    assert len(rendered.lines) == len(rendered.origins)
    assert "| 요구번호 | 분야 | 요구 |" in rendered.lines
    line, origin = located(rendered, "| R02 |")
    assert line == "| R02 | 포장 | 50개/상자 \\| VCI |"            # a pipe inside a cell stays inside the cell
    assert origin.kind == "page" and origin.page == 1 and len(origin.bbox) == 4
    # Table text is rendered once, as table rows, not again as paragraph lines.
    assert sum("R01" in line for line in rendered.lines) == 1
    assert located(rendered, "둘째 쪽")[1].page == 2
    pieces, _ = split_body(rendered.lines, 0, "intake/rfq.pdf")
    kinds = {p.text: p.kind for p in pieces}
    assert kinds["요구번호: R02 · 분야: 포장 · 요구: 50개/상자 | VCI"] == "table_row"
    assert kinds["둘째 쪽 본문입니다."] == "paragraph"                   # a page break also ends the paragraph
    assert kinds["견적 유효기간을 명시하십시오."] == "paragraph"        # a wide vertical gap starts a paragraph


def test_pdf_page_without_text_layer_is_reported(scanned_pdf):
    rendered = render_pdf(scanned_pdf)
    assert [code for code, _, _ in rendered.notes] == ["no_text_layer"]
    assert rendered.notes[0][1].page == 1
    assert split_body(rendered.lines, 0, "scan.pdf")[0] == []


def test_paragraph_lines_are_not_read_as_markdown_markup():
    assert _paragraph_line("# 1 적용 범위") == "\\# 1 적용 범위"
    assert _paragraph_line("| 이건 표가 아니다") == "\\| 이건 표가 아니다"
    assert _paragraph_line("1. 견적 조건") == "1. 견적 조건"


def test_xlsx_sheet_becomes_a_table_with_cell_ranges(make_xlsx):
    def edit(book):
        sheet = book.active
        sheet.title = "견적"
        sheet.append(["품번", "수량", None, "납기"])
        sheet.append(["B-MP120", 2000.0, 310.5, dt.datetime(2026, 11, 30)])
        sheet.append(["B-EM110", 1000, "줄\n바꿈 | 파이프", None])
        sheet.merge_cells("D2:D3")

    rendered = render_xlsx(make_xlsx(edit))
    assert rendered.units == ["견적"]
    assert "## 견적" in rendered.lines
    assert located(rendered, "| 품번 |")[0] == "| 품번 | 수량 | C | 납기 |"      # an empty header cell is named by its column
    line, origin = located(rendered, "| B-MP120 |")
    assert line == "| B-MP120 | 2000 | 310.5 | 2026-11-30 |"
    assert (origin.kind, origin.sheet, origin.cells) == ("cells", "견적", "A2:D2")
    assert located(rendered, "| B-EM110 |")[0] == "| B-EM110 | 1000 | 줄 바꿈 \\| 파이프 | 2026-11-30 |"   # merged value filled
    pieces, _ = split_body(rendered.lines, 0, "intake/quote.xlsx")
    assert [(p.kind, p.section) for p in pieces] == [("table_row", ("견적",))] * 2


def test_xlsx_formula_hidden_empty_and_single_row_sheets(make_xlsx):
    def edit(book):
        book.active.title = "단가"
        book.active.append(["품목", "금액"])
        book.active.append(["소재", 100])
        book.active["B3"] = "=B2*2"
        hidden = book.create_sheet("내부")
        hidden.sheet_state = "hidden"
        hidden["B2"] = "검토 메모"
        book.create_sheet("빈 시트")

    rendered = render_xlsx(make_xlsx(edit))
    assert rendered.units == ["단가", "내부", "빈 시트"]
    notes = {(code, origin.sheet, origin.cells) for code, origin, _ in rendered.notes}
    assert notes == {("formula_without_value", "단가", "B3"), ("hidden_sheet", "내부", None), ("empty_sheet", "빈 시트", None)}
    assert "|  | =B2*2 |" in rendered.lines                            # the formula text stands in for the missing value
    line, origin = located(rendered, "검토 메모")
    assert (line, origin.cells) == ("검토 메모", "B2")                 # a one-row sheet is a paragraph line


def test_xlsx_rows_over_the_limit_are_counted_not_dropped_silently(make_xlsx, monkeypatch):
    monkeypatch.setattr(convert, "MAX_SHEET_ROWS", 3)
    rendered = render_xlsx(make_xlsx(lambda book: [book.active.append([f"r{i}", i]) for i in range(6)]))
    assert [code for code, _, _ in rendered.notes] == ["rows_truncated"]
    assert sum(line.startswith("| r") for line in rendered.lines) == 3


def test_same_bytes_render_the_same_text(make_pdf, make_xlsx):
    pdf = make_pdf(("p", "같은 입력"), ("table", REQUIREMENTS))
    xlsx = make_xlsx(lambda book: book.active.append(["a", "b"]))
    assert render_pdf(pdf).lines == render_pdf(pdf).lines
    assert render_xlsx(xlsx).lines == render_xlsx(xlsx).lines


def test_merge_is_clipped_before_expansion_and_keeps_shifted_origin(make_xlsx, monkeypatch):
    monkeypatch.setattr(convert, "MAX_SHEET_ROWS", 3)
    monkeypatch.setattr(convert, "MAX_WORKBOOK_CELLS", 6)

    def edit(book):
        book.active["C5"] = "품번"
        book.active["D5"] = "수량"
        book.active["C6"] = "제품 A"
        book.active.merge_cells("C6:C15")
    rendered = render_xlsx(make_xlsx(edit))
    assert [code for code, _, _ in rendered.notes] == ["rows_truncated"]
    assert [o.cells for o in rendered.origins if o] == ["C5:D5", "C6:D6", "C7:D7"]


@pytest.mark.parametrize("ending, fails", [("B3", False), ("C3", True)])
def test_sparse_rectangles_share_one_workbook_budget(make_xlsx, monkeypatch, ending, fails):
    monkeypatch.setattr(convert, "MAX_WORKBOOK_CELLS", 12)

    def edit(book):
        for sheet in (book.active, book.create_sheet("다음")):
            sheet["A1"] = "제목"
            sheet[ending] = "항목"
    content = make_xlsx(edit)
    if fails:
        with pytest.raises(convert.WorkbookLimitError, match="변환 범위"):
            render_xlsx(content)
    else:
        assert len(render_xlsx(content).units) == 2


def test_workbook_bytes_checked_before_open(make_xlsx, monkeypatch):
    monkeypatch.setattr(convert, "MAX_WORKBOOK_BYTES", 1024)
    with pytest.raises(convert.WorkbookLimitError, match="압축 해제"):
        render_xlsx(make_xlsx(lambda book: None))
