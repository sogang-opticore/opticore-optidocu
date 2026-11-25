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
- Word(.docx, 표준 라이브러리 zip · XML): 본문의 문단 · 표를 차례대로 읽는다. 쪽은 글꼴 · 프로그램마다 달라지므로 원본 위치는
  쪽이 아니라 **몇 번째 문단**(빈 문단은 세지 않는다) · **몇 번째 표의 몇 번째 행**이다. 제목 스타일(heading N · Title ·
  개요 수준)은 `#` 제목, 자동 번호 · 글머리표 문단은 목록 항목(`- 1.2. 글`, 번호는 글에 남긴다), 표는 Markdown 표(가로
  병합은 칸마다, 세로 병합은 위 칸 값으로 채운다). 머리글 · 바닥글 · 각주 · 메모는 본문이 아니라 읽지 않고, 지운 변경
  내용은 빼고 넣은 변경 내용은 넣는다. 그림은 읽지 않고 진단 image_not_read 를 남긴다.
- 표 칸 안의 `|` 는 `\\|`, 줄바꿈은 빈칸 — 한 행 = 한 줄. 문단 줄이 Markdown 제목 · 표 표시로 읽히면 앞에 `\\` 를 붙인다.
- 같은 바이트면 같은 변환본이 나온다(시각 · 무작위 값을 넣지 않는다).
"""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from contextlib import closing
from dataclasses import dataclass, field
from xml.etree import ElementTree

from optidocu.ingestion.splitter import HEADING

MAX_SHEET_ROWS = 10_000
MAX_SHEET_COLUMNS = 256
MAX_WORKBOOK_CELLS = 200_000
MAX_WORKBOOK_BYTES = 32 * 1024 * 1024
MAX_WORKBOOK_TEXT = 8_000_000
MAX_DOCX_PART_BYTES = 32 * 1024 * 1024     # 압축을 푼 document.xml · styles.xml · numbering.xml 한 부분의 상한


class WorkbookLimitError(ValueError):
    """The original is retained, but this workbook exceeds the conversion budget."""


class DocxLimitError(ValueError):
    """The original is retained, but a part of this Word file is too large to convert."""


@dataclass
class _WorkbookBudget:
    stored: int
    rectangle: int
    merges: int
    text: int


@dataclass(frozen=True)
class Origin:
    """변환본 한 줄(또는 조각)이 온 원본 위치."""

    kind: str           # "lines"(Markdown 원문) · "page"(PDF) · "cells"(Excel) · "paragraph" · "table"(Word)
    lines: str | None = None                          # Markdown 원문 줄 범위(L3 · L3-L5)
    page: int | None = None                           # PDF 쪽(1부터)
    bbox: tuple[float, float, float, float] | None = None   # PDF 쪽 안의 상자(x0, top, x1, bottom · pt)
    sheet: str | None = None                          # Excel 시트 이름
    cells: str | None = None                          # Excel 셀 범위(A3:F3)
    paragraph: int | None = None                      # Word 본문의 몇 번째 문단(1부터, 빈 문단은 세지 않는다)
    table: int | None = None                          # Word 본문의 몇 번째 표(1부터)
    row: int | None = None                            # 그 표의 몇 번째 행(1부터, 머리행이 1)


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


def _sheet_layout(source, budget):
    """Read stored coordinates and merge references without expanding empty or merged cells."""
    from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries
    from openpyxl.xml.constants import SHEET_MAIN_NS
    from openpyxl.xml.functions import iterparse

    row_tag, cell_tag, merge_tag = (f"{{{SHEET_MAIN_NS}}}{tag}" for tag in ("row", "c", "mergeCell"))
    top = left = None
    bottom = right = row = column = 0
    merges = []
    for event, element in iterparse(source, events=("start", "end")):
        if event == "start":
            if element.tag == row_tag:
                row = int(float(element.get("r", row + 1)))
                column = 0
            continue
        if element.tag == cell_tag:
            budget.stored -= 1
            if budget.stored < 0:
                raise WorkbookLimitError(f"Excel 파일의 저장된 셀이 {MAX_WORKBOOK_CELLS:,}개를 초과했다")
            coordinate = element.get("r")
            r, column = coordinate_to_tuple(coordinate) if coordinate else (row, column + 1)
            if len(element):  # Ignore style-only cells when choosing the conversion window.
                top = r if top is None else min(top, r)
                left = column if left is None else min(left, column)
                bottom, right = max(bottom, r), max(right, column)
        elif element.tag == merge_tag:
            if len(merges) >= MAX_WORKBOOK_CELLS:
                raise WorkbookLimitError("Excel 시트의 병합 범위가 너무 많다")
            merges.append(range_boundaries(element.attrib["ref"]))
        element.clear()
    return top, left, bottom, right, merges


def _render_sheet(sheet, formulas, source, budget, out):
    from openpyxl.utils import get_column_letter

    title = sheet.title
    here = Origin("cells", sheet=title)
    out.units.append(title)
    if sheet.sheet_state != "visible":
        out.notes.append(("hidden_sheet", here, f"숨긴 시트 「{title}」도 변환했다"))
    top, left, bottom, right, merges = _sheet_layout(source, budget)
    if top is None:
        out.notes.append(("empty_sheet", here, f"시트 「{title}」에 값이 없다"))
        return
    for c1, r1, c2, r2 in merges:
        if top <= r1 <= bottom and left <= c1 <= right:
            bottom, right = max(bottom, r2), max(right, c2)
    if bottom - top + 1 > MAX_SHEET_ROWS:
        out.notes.append(("rows_truncated", here, f"앞 {MAX_SHEET_ROWS:,}행만 변환했다"))
        bottom = top + MAX_SHEET_ROWS - 1
    width = right - left + 1
    if width > MAX_SHEET_COLUMNS:
        raise WorkbookLimitError(f"시트 「{title}」의 사용 범위가 {MAX_SHEET_COLUMNS}열을 초과했다")
    budget.rectangle -= (bottom - top + 1) * width
    if budget.rectangle < 0:
        raise WorkbookLimitError(f"Excel 파일의 변환 범위가 {MAX_WORKBOOK_CELLS:,}셀을 초과했다")
    window = dict(min_row=top, max_row=bottom, min_col=left, max_col=right, values_only=True)
    grid = {}
    for r, (values, expressions) in enumerate(zip(sheet.iter_rows(**window), formulas.iter_rows(**window)), top):
        for c, (value, formula) in enumerate(zip(values, expressions), left):
            if value is None and isinstance(formula, str) and formula.startswith("="):
                value = formula
                origin = Origin("cells", sheet=title, cells=f"{get_column_letter(c)}{r}")
                out.notes.append(("formula_without_value", origin, "저장된 계산값이 없어 수식 글을 그대로 두었다"))
            if value is not None and str(value).strip():
                grid[r, c] = _value(value)
    for c1, r1, c2, r2 in merges:
        value = grid.get((r1, c1))
        if value is None:
            continue
        end_row, end_col = min(bottom, r2), min(right, c2)
        budget.merges -= (end_row - r1 + 1) * (end_col - c1 + 1)
        if budget.merges < 0:
            raise WorkbookLimitError(f"Excel 파일의 병합 범위가 {MAX_WORKBOOK_CELLS:,}셀을 초과했다")
        for r in range(r1, end_row + 1):
            for c in range(c1, end_col + 1):
                grid[r, c] = value
    if not grid:
        out.notes.append(("empty_sheet", here, f"시트 「{title}」의 변환 범위에 값이 없다"))
        return
    top, bottom = min(r for r, _ in grid), max(r for r, _ in grid)
    left, right = min(c for _, c in grid), max(c for _, c in grid)
    span = (f"{get_column_letter(left)}{{r}}" if left == right
            else f"{get_column_letter(left)}{{r}}:{get_column_letter(right)}{{r}}")
    rows = []
    for r in range(top, bottom + 1):
        row = []
        for c in range(left, right + 1):
            text = _cell(grid.get((r, c)))
            budget.text -= len(text)
            if budget.text < 0:
                raise WorkbookLimitError(f"Excel 변환 텍스트가 {MAX_WORKBOOK_TEXT:,}자를 초과했다")
            row.append(text)
        rows.append(row)
    origins = [Origin("cells", sheet=title, cells=span.format(r=r)) for r in range(top, bottom + 1)]
    out.blank()
    out.add(f"## {title}")
    out.blank()
    if len(rows) < 2:      # 한 행뿐이면 머리행만 남는 표 대신 문단 한 줄로 둔다
        out.add(_paragraph_line(" · ".join(v for v in rows[0] if v)), origins[0])
    else:
        _table(out, rows, origins, lambda i: get_column_letter(left + i))


def render_xlsx(content: bytes) -> Rendered:
    from openpyxl import load_workbook

    out = Rendered()
    budget = _WorkbookBudget(stored=MAX_WORKBOOK_CELLS, rectangle=MAX_WORKBOOK_CELLS, merges=MAX_WORKBOOK_CELLS,
                             text=MAX_WORKBOOK_TEXT)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > MAX_WORKBOOK_BYTES:
            raise WorkbookLimitError(f"Excel 파일의 압축 해제 크기가 {MAX_WORKBOOK_BYTES // 1024**2} MiB를 초과했다")
        options = dict(read_only=True, keep_links=False)
        with (
            closing(load_workbook(io.BytesIO(content), data_only=True, **options)) as values,
            closing(load_workbook(io.BytesIO(content), data_only=False, **options)) as formulas,
        ):
            for sheet in values.worksheets:
                # Read-only worksheets expose no public merge metadata. Use the resolved OOXML part.
                with archive.open(sheet._worksheet_path) as source:
                    _render_sheet(sheet, formulas[sheet.title], source, budget, out)
    out.blank()
    return out


# Word (.docx) ─ WordprocessingML read with the standard library; no part is executed or fetched.
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_PICTURES = ("{http://schemas.openxmlformats.org/drawingml/2006/picture}pic", "{urn:schemas-microsoft-com:vml}imagedata")
_REMOVED = {f"{W}del", f"{W}moveFrom"}                 # tracked deletions are not the document's current text
_SPACES = {f"{W}tab", f"{W}br", f"{W}cr"}
_GANADA = "가나다라마바사아자차카타파하"
_CHOSUNG = "ㄱㄴㄷㄹㅁㅂㅅㅇㅈㅊㅋㅌㅍㅎ"
_ROMAN = ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
          (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"))


def _val(element) -> str:
    return "" if element is None else element.get(f"{W}val", "")


def _docx_part(archive: zipfile.ZipFile, name: str):
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_DOCX_PART_BYTES:
        raise DocxLimitError(f"Word 파일의 {name} 압축 해제 크기가 {MAX_DOCX_PART_BYTES // 1024**2} MiB를 초과했다")
    data = archive.read(info)
    if b"<!DOCTYPE" in data:      # OOXML parts never declare a DTD; refuse entity tricks instead of parsing them
        raise ValueError(f"{name} 에 DTD 선언이 있다")
    return ElementTree.fromstring(data)


def _number(value: int, fmt: str) -> str:
    if fmt in ("upperRoman", "lowerRoman"):
        text, rest = "", value
        for size, letters in _ROMAN:
            count, rest = divmod(rest, size)
            text += letters * count
        return text.upper() if fmt == "upperRoman" else text
    if fmt in ("upperLetter", "lowerLetter"):
        letter = chr(ord("a") + (value - 1) % 26) * ((value - 1) // 26 + 1)
        return letter.upper() if fmt == "upperLetter" else letter
    if fmt == "ganada":
        return _GANADA[(value - 1) % len(_GANADA)]
    if fmt == "chosung":
        return _CHOSUNG[(value - 1) % len(_CHOSUNG)]
    if fmt == "decimalEnclosedCircle" and 1 <= value <= 20:
        return chr(0x245F + value)
    if fmt == "decimalZero":
        return f"{value:02d}"
    return str(value)


def _style_id(paragraph) -> str:
    return _val(paragraph.find(f"{W}pPr/{W}pStyle"))


class _DocxStyles:
    """Heading levels and list numbering that a paragraph takes from its style (following basedOn)."""

    def __init__(self, root):
        self.based: dict[str, str] = {}
        self.levels: dict[str, int] = {}
        self.numbers: dict[str, tuple[str, str]] = {}
        for style in root.iter(f"{W}style") if root is not None else ():
            if style.get(f"{W}type") != "paragraph":
                continue
            sid = style.get(f"{W}styleId", "")
            name = _val(style.find(f"{W}name")).lower()
            if style.find(f"{W}basedOn") is not None:
                self.based[sid] = _val(style.find(f"{W}basedOn"))
            heading = re.fullmatch(r"heading\s*([1-9])", name)
            outline = _val(style.find(f"{W}pPr/{W}outlineLvl"))
            if heading:
                self.levels[sid] = int(heading[1])
            elif name == "title":
                self.levels[sid] = 1
            elif outline.isdigit() and int(outline) < 9:
                self.levels[sid] = int(outline) + 1
            numbered = style.find(f"{W}pPr/{W}numPr")
            if numbered is not None:
                self.numbers[sid] = (_val(numbered.find(f"{W}numId")), _val(numbered.find(f"{W}ilvl")))

    def _inherited(self, sid: str, table: dict):
        for _ in range(10):
            if sid in table:
                return table[sid]
            if sid not in self.based:
                return None
            sid = self.based[sid]
        return None

    def heading(self, paragraph) -> int | None:
        outline = _val(paragraph.find(f"{W}pPr/{W}outlineLvl"))
        if outline.isdigit():
            return int(outline) + 1 if int(outline) < 9 else None      # 9 = body text
        return self._inherited(_style_id(paragraph), self.levels)

    def numbering(self, paragraph) -> tuple[str, str] | None:
        direct = paragraph.find(f"{W}pPr/{W}numPr")
        if direct is not None and direct.find(f"{W}numId") is not None:
            return _val(direct.find(f"{W}numId")), _val(direct.find(f"{W}ilvl"))
        return self._inherited(_style_id(paragraph), self.numbers)


class _DocxNumbering:
    """Word computes list numbers at display time; replay the counters so clause numbers stay in the text."""

    def __init__(self, root):
        self.levels: dict[str, dict[int, tuple[int, str, str, str]]] = {}   # abstractNumId → ilvl → (start, fmt, text, style)
        self.nums: dict[str, tuple[str, dict[int, int]]] = {}               # numId → (abstractNumId, start overrides)
        self.counts: dict[str, list[int | None]] = {}
        self.restarted: set[tuple[str, int]] = set()
        for abstract in root.iter(f"{W}abstractNum") if root is not None else ():
            levels = {}
            for level in abstract.findall(f"{W}lvl"):
                i = int(level.get(f"{W}ilvl", "0"))
                start = _val(level.find(f"{W}start"))
                text = level.find(f"{W}lvlText")
                levels[i] = (int(start) if start.isdigit() else 1, _val(level.find(f"{W}numFmt")) or "decimal",
                             _val(text) if text is not None else f"%{i + 1}.", _val(level.find(f"{W}pStyle")))
            self.levels[abstract.get(f"{W}abstractNumId", "")] = levels
        for num in root.iter(f"{W}num") if root is not None else ():
            overrides = {int(o.get(f"{W}ilvl", "0")): int(_val(o.find(f"{W}startOverride")))
                         for o in num.findall(f"{W}lvlOverride") if _val(o.find(f"{W}startOverride")).isdigit()}
            self.nums[num.get(f"{W}numId", "")] = (_val(num.find(f"{W}abstractNumId")), overrides)

    def label(self, num_id: str, ilvl: str, style_id: str) -> tuple[str, bool] | None:
        """Advance the list counter; (label, is_bullet), or None when the paragraph carries no list number."""
        abstract, overrides = self.nums.get(num_id, ("", {}))
        levels = self.levels.get(abstract)
        if not levels:                                      # numId 0 switches numbering off
            return None
        level = int(ilvl) if ilvl.isdigit() else next((i for i, v in levels.items() if v[3] and v[3] == style_id), 0)
        if level not in levels or level > 8:
            return None
        counts = self.counts.setdefault(abstract, [None] * 9)
        if level in overrides and (num_id, level) not in self.restarted:
            self.restarted.add((num_id, level))
            counts[level] = overrides[level] - 1
        counts[level] = levels[level][0] if counts[level] is None else counts[level] + 1
        counts[level + 1:] = [None] * (8 - level)
        start, fmt, text, _style = levels[level]
        if fmt in ("bullet", "none"):
            return "", True

        def value(match) -> str:
            k = int(match[1]) - 1
            known = levels.get(k, (1, "decimal", "", ""))
            return _number(counts[k] if counts[k] is not None else known[0], known[1])

        return re.sub(r"%([1-9])", value, text).strip(), False


def _docx_blocks(container):
    """Top-level paragraphs and tables in reading order, looking inside content controls."""
    for child in container:
        if child.tag in (f"{W}p", f"{W}tbl"):
            yield child
        elif child.tag in (f"{W}sdt", f"{W}customXml"):
            yield from _docx_blocks(child.find(f"{W}sdtContent") if child.tag == f"{W}sdt" else child)


def _docx_text(node, parts: list[str]) -> None:
    for child in node:
        if child.tag in _REMOVED:
            continue
        if child.tag == f"{W}t":
            parts.append(child.text or "")
        elif child.tag in _SPACES:
            parts.append(" ")
        _docx_text(child, parts)


def _paragraph_text(paragraph) -> str:
    parts: list[str] = []
    _docx_text(paragraph, parts)
    return " ".join("".join(parts).split())


def _docx_rows(table) -> list[list[str]]:
    rows, above = [], {}
    for tr in table.findall(f"{W}tr"):
        before = _val(tr.find(f"{W}trPr/{W}gridBefore"))
        row = [""] * (int(before) if before.isdigit() else 0)
        for tc in tr.findall(f"{W}tc"):
            span = _val(tc.find(f"{W}tcPr/{W}gridSpan"))
            merge = tc.find(f"{W}tcPr/{W}vMerge")
            column = len(row)
            if merge is not None and _val(merge) != "restart":     # continues the cell above
                text = above.get(column, "")
            else:
                text = " ".join(t for t in (_paragraph_text(p) for p in tc.iter(f"{W}p")) if t)
            for i in range(int(span) if span.isdigit() else 1):
                row.append(text)
                above[column + i] = text
        rows.append([_cell(v) for v in row])
    return rows


def render_docx(content: bytes) -> Rendered:
    out = Rendered()
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        document = _docx_part(archive, "word/document.xml")
        styles = _DocxStyles(_docx_part(archive, "word/styles.xml"))
        numbering = _DocxNumbering(_docx_part(archive, "word/numbering.xml"))
    body = document.find(f"{W}body") if document is not None else None
    if body is None:
        raise ValueError("word/document.xml 에 본문이 없다")
    paragraphs = tables = 0
    in_list = False
    for block in _docx_blocks(body):
        if block.tag == f"{W}tbl":
            tables += 1
            rows = [r for r in _docx_rows(block) if any(r)]
            if not rows:
                continue
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            origins = [Origin("table", table=tables, row=i) for i in range(1, len(rows) + 1)]
            out.blank()
            if len(rows) < 2:
                out.add(_paragraph_line(" ".join(v for v in rows[0] if v)), origins[0])
            else:
                _table(out, rows, origins, lambda i: f"열 {i + 1}")
            out.blank()
            in_list = False
            continue
        numbered = styles.numbering(block)
        label = numbering.label(*numbered, _style_id(block)) if numbered else None   # empty items still count
        text = _paragraph_text(block)
        if not text:
            continue
        paragraphs += 1
        origin = Origin("paragraph", paragraph=paragraphs)
        level = styles.heading(block)
        if level:
            out.blank()
            out.add("#" * min(level, 6) + " " + (f"{label[0]} {text}" if label and label[0] else text), origin)
            out.blank()
            in_list = False
        elif label is not None:
            if not in_list:
                out.blank()
            out.add("- " + (f"{label[0]} {text}" if label[0] else text), origin)
            in_list = True
        else:
            out.blank()
            out.add(_paragraph_line(text), origin)
            out.blank()
            in_list = False
    pictures = sum(1 for tag in _PICTURES for _ in body.iter(tag))
    if pictures:
        out.notes.append(("image_not_read", None, f"그림 {pictures}개는 읽지 않았다(글만 변환)"))
    out.blank()
    return out
