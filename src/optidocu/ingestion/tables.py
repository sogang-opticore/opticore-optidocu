"""Markdown 표 다루기 — 칸 가르기 · 구분 행 알아보기(1.1.2 A4)."""

from __future__ import annotations

import re

_SEPARATOR = re.compile(r"^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?$")


def cells(row: str) -> list[str]:
    """표 한 행을 칸 목록으로 — 앞뒤의 `|` 하나씩을 떼고 `|` 로 나눈 뒤 칸마다 앞뒤 빈칸을 걷는다."""
    body = row.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|"):
        body = body[:-1]
    return [c.strip() for c in body.split("|")]


def is_separator(row: str) -> bool:
    """머리행 아래의 구분 행(`| --- | :---: |`)인가."""
    return bool(_SEPARATOR.match(row.strip()))
