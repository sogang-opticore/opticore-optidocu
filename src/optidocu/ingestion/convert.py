"""PDF · Excel → Markdown 변환본 — 변환본의 줄마다 원본 위치(쪽 · 셀)를 단다(1.1.3 다형식 로더).

변환본은 기존 Markdown 분할(splitter)을 그대로 쓰기 위한 중간 글이다. 조각의 줄 범위는 변환본의 줄이고,
원본 위치는 `Rendered.origins`(줄마다 하나)로 되짚는다 — 데이터 안내의 「변환본을 쓰면 원본과 문단/쪽 · 시트/셀 대응을
기록한다」를 담는 자리다. 공통 구조(0.2)의 원문 위치 갈래(쪽 · 셀)는 아직 더하지 않았다.

- PDF(pdfplumber): 쪽마다 선으로 그은 표를 찾아 Markdown 표로, 표 밖의 글줄은 문단으로 둔다. 위에서 아래 차례다.
  줄 사이가 줄 높이만큼 벌어지면 문단을 끊고, 쪽 사이에는 빈 줄을 둔다(문단이 쪽을 넘어 잇지 않는다).
  글 층이 없는 쪽(스캔 등)은 진단 no_text_layer — OCR 은 범위 밖이다.
- Excel(openpyxl): 시트마다 `## <시트 이름>` 아래 Markdown 표 하나. 값이 있는 범위의 첫 행이 머리행이고, 빈 머리 칸은
  열 문자(C)로 부른다. 병합 셀은 범위 전체에 값을 채운다. 수식은 저장된 값을 쓰고, 저장된 값이 없으면 수식 글을 두고
  진단 formula_without_value. 숨긴 시트는 진단 hidden_sheet, 값이 없는 시트는 진단 empty_sheet.
- 표 칸 안의 `|` 는 `\\|`, 줄바꿈은 빈칸 — 한 행 = 한 줄. 문단 줄이 Markdown 제목 · 표 표시로 읽히면 앞에 `\\` 를 붙인다.
- 같은 바이트면 같은 변환본이 나온다(시각 · 무작위 값을 넣지 않는다).
"""

from __future__ import annotations

import datetime as dt
import io
from dataclasses import dataclass, field

from optidocu.ingestion.splitter import HEADING

MAX_SHEET_ROWS = 10_000     # 시트 하나에서 변환하는 행의 상한 — 넘는 행은 버리지 않고 진단 rows_truncated 로 알린다


@dataclass(frozen=True)
class Origin:
    """변환본 한 줄(또는 조각)이 온 원본 위치."""

    kind: str                                         # "lines"(Markdown 원문) · "page"(PDF) · "cells"(Excel)
    lines: str | None = None                          # Markdown 원문 줄 범위(L3 · L3-L5)
    page: int | None = None                           # PDF 쪽(1부터)
    bbox: tuple[float, float, float, float] | None = None   # PDF 쪽 안의 상자(x0, top, x1, bottom · pt)
    sheet: str | None = None                          # Excel 시트 이름
    cells: str | None = None                          # Excel 셀 범위(A3:F3)


@dataclass
class Rendered:
    lines: list[str] = field(default_factory=list)
    origins: list[Origin | None] = field(default_factory=list)   # lines 와 같은 길이 — 빈 줄 · 구분 행 · 시트 제목은 None
    notes: list[tuple[str, Origin | None, str]] = field(default_factory=list)   # 진단 (code, 원본 위치, 까닭)
    units: list[str] = field(default_factory=list)   # 원본의 쪽(p1 …) 또는 시트 이름 — 처리한 차례

    def add(self, line: str, origin: Origin | None = None) -> None:
        self.lines.append(line)
        self.origins.append(origin)

    def blank(self) -> None:
        if self.lines and self.lines[-1] != "":
            self.add("")


def _cell(value: object) -> str:
    text = " ".join(str(value).split()) if value is not None else ""
    return text.replace("|", "\\|")


def _paragraph_line(text: str) -> str:
    return "\\" + text if text.startswith("|") or HEADING.match(text) else text


def _table(out: Rendered, rows: list[list[str]], origins: list[Origin], unnamed) -> None:
    header = [name or unnamed(i) for i, name in enumerate(rows[0])]
    out.add("| " + " | ".join(header) + " |", origins[0])
    out.add("|" + " --- |" * len(header))
    for values, origin in zip(rows[1:], origins[1:]):
        out.add("| " + " | ".join(values) + " |", origin)


def _box(item: dict) -> tuple[float, float, float, float]:
    return tuple(round(float(item[k]), 1) for k in ("x0", "top", "x1", "bottom"))


def render_pdf(content: bytes) -> Rendered:
    import pdfplumber

    out = Rendered()
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            out.units.append(f"p{number}")
            here = Origin("page", page=number)
            tables = [t for t in page.find_tables() if t.rows]
            boxes = [t.bbox for t in tables]

            def in_table(line: dict) -> bool:
                middle = (line["top"] + line["bottom"]) / 2
                return any(x0 <= line["x1"] and line["x0"] <= x1 and top <= middle <= bottom
                           for x0, top, x1, bottom in boxes)

            lines = [ln for ln in page.extract_text_lines(return_chars=False) if ln["text"].strip() and not in_table(ln)]
            if not page.chars:
                out.notes.append(("no_text_layer", here, f"{number}쪽에 글 층이 없다(스캔 등) — 글을 뽑지 않았다"))
            items = [(ln["top"], 0, ln) for ln in lines] + [(t.bbox[1], 1, t) for t in tables]
            previous = None
            out.blank()
            for _top, is_table, item in sorted(items, key=lambda x: (x[0], x[1])):
                if is_table:
                    data = [[_cell(c) for c in row] for row in item.extract()]
                    row_origins = [Origin("page", page=number, bbox=tuple(round(float(v), 1) for v in r.bbox))
                                   for r in item.rows]
                    out.blank()
                    if len(data) < 2:
                        out.add(_paragraph_line(" ".join(v for v in data[0] if v)), row_origins[0])
                    else:
                        _table(out, data, row_origins, lambda i: f"열 {i + 1}")
                    out.blank()
                    previous = None
                    continue
                height = item["bottom"] - item["top"]
                if previous is not None and item["top"] - previous["bottom"] > max(height, previous["bottom"] - previous["top"]):
                    out.blank()
                out.add(_paragraph_line(" ".join(item["text"].split())), Origin("page", page=number, bbox=_box(item)))
                previous = item
    out.blank()
    return out


def _value(value: object) -> object:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dt.datetime) and value.time() == dt.time():
        return value.date().isoformat()      # Excel stores a plain date as midnight
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    return value


def render_xlsx(content: bytes) -> Rendered:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    out = Rendered()
    values_book = load_workbook(io.BytesIO(content), data_only=True)
    formula_book = load_workbook(io.BytesIO(content), data_only=False)
    for sheet in values_book.worksheets:
        title = sheet.title
        out.units.append(title)
        formulas = formula_book[title]
        if sheet.sheet_state != "visible":
            out.notes.append(("hidden_sheet", Origin("cells", sheet=title), f"숨긴 시트 「{title}」도 변환했다"))
        grid: dict[tuple[int, int], object] = {}
        for row in sheet.iter_rows():
            for cell in row:
                value = cell.value
                if value is None:
                    formula = formulas.cell(cell.row, cell.column).value
                    if isinstance(formula, str) and formula.startswith("="):
                        value = formula
                        out.notes.append(("formula_without_value", Origin("cells", sheet=title, cells=cell.coordinate),
                                          "저장된 계산값이 없어 수식 글을 그대로 두었다"))
                if value is not None and str(value).strip():
                    grid[(cell.row, cell.column)] = _value(value)
        for merged in sheet.merged_cells.ranges:
            value = grid.get((merged.min_row, merged.min_col))
            if value is not None:
                for r in range(merged.min_row, merged.max_row + 1):
                    for c in range(merged.min_col, merged.max_col + 1):
                        grid[(r, c)] = value
        if not grid:
            out.notes.append(("empty_sheet", Origin("cells", sheet=title), f"시트 「{title}」에 값이 없다"))
            continue
        top, bottom = min(r for r, _ in grid), max(r for r, _ in grid)
        left, right = min(c for _, c in grid), max(c for _, c in grid)
        if bottom - top + 1 > MAX_SHEET_ROWS:
            out.notes.append(("rows_truncated", Origin("cells", sheet=title),
                              f"{bottom - top + 1:,}행 가운데 앞 {MAX_SHEET_ROWS:,}행만 변환했다"))
            bottom = top + MAX_SHEET_ROWS - 1
        span = (f"{get_column_letter(left)}{{r}}" if left == right
                else f"{get_column_letter(left)}{{r}}:{get_column_letter(right)}{{r}}")
        rows = [[_cell(grid.get((r, c))) for c in range(left, right + 1)] for r in range(top, bottom + 1)]
        origins = [Origin("cells", sheet=title, cells=span.format(r=r)) for r in range(top, bottom + 1)]
        out.blank()
        out.add(f"## {title}")
        out.blank()
        if len(rows) < 2:      # 한 행뿐이면 머리행만 남는 표 대신 문단 한 줄로 둔다
            out.add(_paragraph_line(" · ".join(v for v in rows[0] if v)), origins[0])
        else:
            _table(out, rows, origins, lambda i: get_column_letter(left + i))
    out.blank()
    return out
