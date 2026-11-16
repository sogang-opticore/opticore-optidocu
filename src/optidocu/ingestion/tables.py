"""Markdown 표 다루기 — 칸 가르기 · 구분 행 알아보기 · 표 행 하나를 「열 이름: 값」 글로(1.1.2 A4)."""

from __future__ import annotations

import re
from itertools import zip_longest

_SEPARATOR = re.compile(r"^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?$")
_DELIMITER = re.compile(r"(?<!\\)\|")      # 칸 가름 = escape(`\|`) 되지 않은 `|`


def cells(row: str) -> list[str]:
    r"""표 한 행을 칸 목록으로 — 앞뒤의 `|` 하나씩을 떼고 `|` 로 나눈 뒤 칸마다 앞뒤 빈칸을 걷는다.

    GFM 표 규칙대로 `\|` 는 칸을 가르지 않고 글자 `|` 로 남는다(인라인 코드 안에서도 같다 — GFM 은 escape 만 받는다).
    팀원 리뷰(2026-11-16) 1.1.2 ②: `A \| B` 가 든 칸이 둘로 갈라졌다.
    """
    body = row.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [c.strip().replace("\\|", "|") for c in _DELIMITER.split(body)]


def is_separator(row: str) -> bool:
    """머리행 아래의 구분 행(`| --- | :---: |`)인가."""
    return bool(_SEPARATOR.match(row.strip()))


def row_text(header: list[str], values: list[str]) -> str:
    """머리행을 붙인 표 행 글 — `열 이름: 값` 을 ` · ` 로 잇는다. 빈 칸은 `열 이름:` 으로 남긴다(양식의 빈칸)."""
    pieces = []
    for name, value in zip_longest(header, values, fillvalue=""):
        if name and value:
            pieces.append(f"{name}: {value}")
        elif name:
            pieces.append(f"{name}:")
        elif value:
            pieces.append(value)
    return " · ".join(pieces)
