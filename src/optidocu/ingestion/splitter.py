"""본문 분할 — 제목 경로 · 문단 · 목록 항목 · 표 행으로 자르고 조각마다 원문 줄 범위를 단다(1.1.2 A3 · A4 · A5).

- 머리말(제목 줄 + 머리말 줄)은 조각이 아니다. 본문은 머리말 다음 줄부터다.
- 제목(`#` · `##` …)은 조각이 아니라 그 아래 조각의 제목 경로(section)가 된다. 문서 첫 줄의 제목은 문서 정보의 title 이다.
- 표: 행 하나 = 조각 하나 · 머리행을 행마다 붙인다(`열 이름: 값`). 머리행 · 구분 행은 조각이 아니다. 칸이 모두 빈 행은 건너뛴다.
  칸 가름은 GFM 대로 escape 되지 않은 `|` 뿐이다(`\\|` 는 글자). 행의 칸 수가 머리행과 다르면 칸을 버리지 않고(이름 없는 값은 값만)
  진단 table_cell_count 를 남긴다 — 열 이름 맞춤은 사람이 확인한다(팀원 리뷰 2026-11-16 1.1.2 ②).
- 목록: 항목 하나 = 조각 하나. 들여 쓴 이어지는 줄은 그 항목에 붙는다. 표시(`-` · `1.`)는 글에서 뗀다.
- 문단: 빈 줄 · 제목 · 표 · 목록이 나오기 전까지 이어진 줄. 상한(MAX_CHARS)을 넘으면 줄 경계에서 나눈다 —
  원문 위치가 줄 범위라 한 줄 안에서는 자르지 않는다(상한을 넘는 한 줄은 그대로 한 조각). 겹침은 두지 않는다.
- 상한을 넘는 조각(긴 한 줄 · 표 행 · 목록 항목)은 자르지 않고 그대로 두되 세고(oversize_lines · oversize_rows ·
  oversize_items) 진단 oversize_chunk 를 남긴다 — 검색용 하위 범위는 조각 ID 를 바꾸지 않도록 1.1.5 색인이 따로 만든다
  (팀원 리뷰 2026-11-16 1.1.2 ③).
- 링크는 글에 이름만 남기고, 대상은 저장소 뿌리 기준 경로로 refs 에 모은다(따라가 읽지 않는다).
- 글은 줄 끝 빈칸을 걷고 줄바꿈(`\n`)으로 잇는다 — 그 밖의 글자는 원문 그대로다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from optidocu.ingestion.links import resolve, strip_links
from optidocu.ingestion.tables import cells, is_separator, row_text

MAX_CHARS = 800
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
LIST_ITEM = re.compile(r"^(?:[-*+]|\d{1,3}[.)])\s+")


@dataclass(frozen=True)
class Piece:
    """공통 구조로 바꾸기 전의 조각 — start · end 는 1부터 센 줄 번호."""

    kind: str
    start: int
    end: int
    section: tuple[str, ...]
    text: str
    table_header: tuple[str, ...] | None = None
    refs: tuple[str, ...] = ()


@dataclass
class SplitStats:
    empty_rows: int = 0
    split_paragraphs: int = 0
    oversize_lines: int = 0       # 상한을 넘는 문단 줄(한 줄은 자르지 않는다)
    oversize_rows: int = 0        # 상한을 넘는 표 행(한 행 = 한 줄 = 한 조각)
    oversize_items: int = 0       # 상한을 넘는 목록 항목(이어지는 줄까지 한 조각)
    unseparated_tables: int = 0
    longest: int = 0
    kinds: dict[str, int] = field(default_factory=lambda: {"paragraph": 0, "list_item": 0, "table_row": 0})
    notes: list[tuple[str, int, int, str]] = field(default_factory=list)   # 진단 (code, 시작 줄, 끝 줄, 까닭) — 줄은 1부터


def _refs(doc_path: str, targets: list[str]) -> tuple[str, ...]:
    out: list[str] = []
    for t in targets:
        r = resolve(doc_path, t)
        if r not in out:
            out.append(r)
    return tuple(out)


def _starts_block(line: str) -> bool:
    return line.startswith("|") or HEADING.match(line) is not None or LIST_ITEM.match(line) is not None


class _Splitter:
    def __init__(self, lines: list[str], doc_path: str, max_chars: int):
        self.lines = [ln.rstrip() for ln in lines]
        self.doc_path = doc_path
        self.max_chars = max_chars
        self.stack: list[tuple[int, str]] = []
        self.pieces: list[Piece] = []
        self.stats = SplitStats()

    @property
    def section(self) -> tuple[str, ...]:
        return tuple(text for _, text in self.stack)

    def emit(self, kind: str, start: int, end: int, raw: list[str]) -> None:
        text, targets = strip_links("\n".join(raw))
        self.add(Piece(kind, start, end, self.section, text, None, _refs(self.doc_path, targets)))

    def add(self, piece: Piece) -> None:
        self.pieces.append(piece)
        self.stats.kinds[piece.kind] += 1
        self.stats.longest = max(self.stats.longest, len(piece.text))
        if len(piece.text) > self.max_chars:
            if piece.kind == "table_row":
                self.stats.oversize_rows += 1
            elif piece.kind == "list_item":
                self.stats.oversize_items += 1
            self.stats.notes.append(("oversize_chunk", piece.start, piece.end,
                                     f"{piece.kind} {len(piece.text):,}자 > 상한 {self.max_chars:,}자 — 자르지 않았다"))

    def heading(self, i: int) -> int:
        m = HEADING.match(self.lines[i])
        level, (text, _) = len(m.group(1)), strip_links(m.group(2))
        self.stack = [s for s in self.stack if s[0] < level] + [(level, text)]
        return i + 1

    def table(self, i: int) -> int:
        j = i
        while j < len(self.lines) and self.lines[j].startswith("|"):
            j += 1
        if j - i < 2 or not is_separator(self.lines[i + 1]):
            self.stats.unseparated_tables += 1
            self.paragraph_lines(i, j - 1)
            return j
        header = tuple(strip_links(c)[0] for c in cells(self.lines[i]))
        for r in range(i + 2, j):
            parts = [strip_links(c) for c in cells(self.lines[r])]
            values = [p[0] for p in parts]
            if not any(values):
                self.stats.empty_rows += 1
                continue
            if len(values) != len(header):
                self.stats.notes.append(("table_cell_count", r + 1, r + 1,
                                         f"표 행의 칸이 {len(values)}개다(머리행 {len(header)}개) — 칸을 버리지 않고 남겼다"))
            targets = [t for _, ts in parts for t in ts]
            text = row_text(list(header), values)
            self.add(Piece("table_row", r + 1, r + 1, self.section, text, header, _refs(self.doc_path, targets)))
        return j

    def list_item(self, i: int) -> int:
        j = i + 1
        while j < len(self.lines) and self.lines[j].strip() and self.lines[j][:1].isspace():
            j += 1
        first = LIST_ITEM.sub("", self.lines[i], count=1)
        self.emit("list_item", i + 1, j, [first] + [ln.strip() for ln in self.lines[i + 1:j]])
        return j

    def paragraph(self, i: int) -> int:
        j = i
        while j + 1 < len(self.lines) and self.lines[j + 1].strip() and not _starts_block(self.lines[j + 1]):
            j += 1
        self.paragraph_lines(i, j)
        return j + 1

    def paragraph_lines(self, i: int, j: int) -> None:
        group: list[int] = []
        pieces_before = len(self.pieces)
        for k in range(i, j + 1):
            if len(self.lines[k]) > self.max_chars:
                self.stats.oversize_lines += 1
            if group and len("\n".join(self.lines[g] for g in group + [k])) > self.max_chars:
                self.emit("paragraph", group[0] + 1, group[-1] + 1, [self.lines[g] for g in group])
                group = []
            group.append(k)
        self.emit("paragraph", group[0] + 1, group[-1] + 1, [self.lines[g] for g in group])
        if len(self.pieces) - pieces_before > 1:
            self.stats.split_paragraphs += 1

    def run(self, start: int) -> None:
        i = start
        while i < len(self.lines):
            line = self.lines[i]
            if not line.strip():
                i += 1
            elif HEADING.match(line):
                i = self.heading(i)
            elif line.startswith("|"):
                i = self.table(i)
            elif LIST_ITEM.match(line):
                i = self.list_item(i)
            else:
                i = self.paragraph(i)


def split_body(lines: list[str], start: int, doc_path: str, max_chars: int = MAX_CHARS) -> tuple[list[Piece], SplitStats]:
    """lines = 문서 줄 목록(줄바꿈 없이) · start = 본문 첫 줄의 0부터 센 자리(= 머리말 끝 줄 번호)."""
    s = _Splitter(lines, doc_path, max_chars)
    s.run(start)
    return s.pieces, s.stats
