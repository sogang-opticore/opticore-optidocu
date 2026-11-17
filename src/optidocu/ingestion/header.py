"""문서 머리말 읽기 — 줄 꼴 · 표 꼴 · 줄 + 표 세 꼴을 문서 정보로(1.1.2 A2).

- 줄 꼴: 제목 다음의 `이름: 값 · 이름: 값` 줄들. ` · ` 로 나눈 조각이 `이름: 값` 꼴이 아니면 앞 값에 붙인다.
- 표 꼴: 머리 행이 `| 항목 | 내용 |` 인 두 칸 표(한 행에 이름 하나).
- 줄 + 표: 줄 꼴 다음(빈 줄을 두고) 표 꼴.
- 머리말로 인정하려면 `문서번호` 가 있어야 한다. 없으면 머리말 없음(none)으로 보고 제목 다음 줄부터 본문이다.
- 「항목 | 내용」 표는 **문서번호(문서 신원)를 가질 때만** 머리말이다. 줄 꼴이 이미 문서번호를 가졌고 표에는 없으면
  그 표는 본문이다(팀원 리뷰 2026-11-16 · H21-Q 의 견적 표가 머리말로 흡수돼 `310원/개` 행이 조각이 되지 못했다).
  그런 표에 머리말 이름(HEADER_TABLE_KEYS)이 섞여 있으면 모호하다 — 본문에 두고 진단(header_table_in_body)을 남긴다.
- 묶은 칸 `<X>번호·개정 | 값 / 값` 은 둘로 푼다 — `문서번호` · `개정`, `요청번호` · `요청개정`(줄 꼴의 이름과 같게).
  그 밖의 이름 · 값은 원문 그대로 둔다. 한 머리말에 같은 이름이 또 나오면 값을 ` · ` 로 잇는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from optidocu.ingestion.tables import cells, is_separator

PAIR = re.compile(r"^([^:|\[\]]{1,12}?):\s*(.*)$")
HEADER_TABLE = ["항목", "내용"]
IDENTITY = "문서번호"
# 공유판 AUTO-RFQ-2026-11-05-r1 에서 문서번호가 든 머리말 표(표 꼴 242 · 줄 + 표 29)에 나온 이름 22가지 —
# 문서번호 없는 「항목 | 내용」 표에 이 이름이 섞이면 머리말인지 본문인지 모호하다(본문에 두고 진단만 남긴다)
HEADER_TABLE_KEYS = frozenset({
    "A 수신", "A 열람 가능", "개정", "대상", "문서번호", "문서번호·개정", "문서상태", "발송", "상태", "수신자·공유",
    "수신자·역할", "열람 가능", "요청번호·개정", "요청행·대상", "작성·발행", "작성·확인 역할", "작성자·역할", "적용 대상",
    "효력", "효력 시작", "효력 종료", "효력 종료(미포함)",
})
_NUMBER_REV = re.compile(r"^(.+)번호·개정$")


@dataclass(frozen=True)
class Header:
    form: str = "none"
    fields: dict[str, str] = field(default_factory=dict)
    end_line: int = 0
    title: str = ""
    notes: tuple[tuple[str, int, int, str], ...] = ()   # 진단 (code, 시작 줄, 끝 줄, 까닭) — 줄은 1부터

    @property
    def target(self) -> str | None:
        return self.fields.get("대상")


def _put(fields: dict[str, str], key: str, value: str) -> None:
    key, value = key.strip(), value.strip()
    m = _NUMBER_REV.match(key)
    parts = value.split(" / ")
    pairs = [(key, value)]
    if m and len(parts) == 2:
        prefix = m.group(1)
        pairs = [(f"{prefix}번호", parts[0].strip()), ("개정" if prefix == "문서" else f"{prefix}개정", parts[1].strip())]
    for k, v in pairs:
        fields[k] = f"{fields[k]} · {v}" if k in fields else v


def _is_pair_line(line: str) -> bool:
    return bool(line.strip()) and not line.startswith(("|", "#")) and PAIR.match(line.split(" · ")[0].strip()) is not None


def _read_line_block(lines: list[str], fields: dict[str, str]) -> None:
    """이어지는 값(` · ` 뒤의 `이름: 값` 꼴이 아닌 조각)을 먼저 그 이름의 값에 모은 뒤 칸을 넣는다 — 묶은 칸
    (`문서번호·개정: a / b · 보충 설명`)을 둘로 푼 뒤에 이어 붙이면 풀기 전 이름이 없어 KeyError 가 났다(팀원 리뷰 1.1.2 ②)."""
    for line in lines:
        pairs: list[list[str]] = []
        for part in line.split(" · "):
            m = PAIR.match(part.strip())
            if m:
                pairs.append([m.group(1).strip(), m.group(2).strip()])
            elif pairs:
                pairs[-1][1] = f"{pairs[-1][1]} · {part.strip()}"
        for key, value in pairs:
            _put(fields, key, value)


def _read_table_block(rows: list[str], fields: dict[str, str], first_line: int, notes: list) -> None:
    """두 칸(이름 | 값) 행을 읽는다. 칸 수가 둘이 아니면 칸을 버리지 않고 값 칸들을 ` | ` 로 이어 두고 진단을 남긴다.
    이름 칸이 빈 행은 줄 꼴의 이어지는 값처럼 앞 이름의 값에 ` · ` 로 잇는다."""
    last = None
    for k, row in enumerate(rows[1:], start=first_line + 1):
        if is_separator(row):
            continue
        got = cells(row)
        if not any(got):
            continue
        if len(got) != 2:
            notes.append(("table_cell_count", k, k, f"머리말 표 행의 칸이 {len(got)}개다(머리행 2개) — 값 칸을 ` | ` 로 이어 두었다"))
        name, value = got[0], " | ".join(got[1:])
        if name:
            last = name
            _put(fields, name, value)
        elif last is not None and value:
            for key in _last_keys(fields, last):
                fields[key] = f"{fields[key]} · {value}"


def _last_keys(fields: dict[str, str], name: str) -> list[str]:
    """앞 행 이름이 묶은 칸이었으면 푼 뒤의 마지막 이름에 잇는다(`문서번호·개정` → `개정`)."""
    if name in fields:
        return [name]
    m = _NUMBER_REV.match(name)
    if m:
        key = "개정" if m.group(1) == "문서" else f"{m.group(1)}개정"
        return [key] if key in fields else []
    return []


def parse_header(lines: list[str]) -> Header:
    """lines = 문서 줄 목록(줄바꿈 없이). end_line = 머리말 마지막 줄 번호(1부터) — 본문은 그다음 줄부터."""
    title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else ""
    start = 1 if title else 0
    n = len(lines)
    i = start
    while i < n and not lines[i].strip():
        i += 1
    j = i
    while j < n and _is_pair_line(lines[j]):
        j += 1
    t = j
    while t < n and not lines[t].strip():
        t += 1
    u = t
    if t < n and lines[t].startswith("|") and cells(lines[t]) == HEADER_TABLE:
        while u < n and lines[u].startswith("|"):
            u += 1
    fields: dict[str, str] = {}
    _read_line_block(lines[i:j], fields)
    table: dict[str, str] = {}
    table_notes: list[tuple[str, int, int, str]] = []
    _read_table_block(lines[t:u], table, t + 1, table_notes)
    has_line, has_table = j > i, u > t
    notes: tuple[tuple[str, int, int, str], ...] = tuple(table_notes)
    if has_table and IDENTITY not in table and IDENTITY in fields:
        # 줄 꼴이 이미 문서 신원을 가졌고 표에는 없다 → 그 표는 본문이다(머리말은 줄 꼴에서 끝난다 · 표의 진단은 본문 분할이 다시 잰다)
        notes = ()
        mixed_in = sorted(HEADER_TABLE_KEYS & set(table))
        if mixed_in:
            notes = (("header_table_in_body", t + 1, u,
                      f"문서번호 없는 「항목 | 내용」 표에 머리말 이름이 있다: {' · '.join(mixed_in[:5])} — 본문으로 두었다"),)
        has_table, u, table = False, t, {}
    for k, v in table.items():                  # 같은 이름이 줄 꼴에도 있으면 값을 ` · ` 로 잇는다
        fields[k] = f"{fields[k]} · {v}" if k in fields else v
    if IDENTITY not in fields or not (has_line or has_table):
        return Header(form="none", fields={}, end_line=start, title=title)    # 머리말 없음 — 제목 다음 줄부터 모두 본문
    form = "mixed" if has_line and has_table else "line" if has_line else "table"
    return Header(form=form, fields=fields, end_line=u if has_table else j, title=title, notes=notes)
