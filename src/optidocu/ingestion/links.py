"""본문 링크 — 조각 글에는 링크 이름만 남기고 대상 경로는 따로 모은다. 대상 문서를 따라가 읽지 않는다."""

from __future__ import annotations

import posixpath
import re

LINK = re.compile(r"!?\[([^\]]*)\]\(([^)\s]*)\)")


def strip_links(text: str) -> tuple[str, list[str]]:
    """`[이름](대상)` 을 `이름` 으로 바꾼 글과, 나온 차례대로의 대상 목록."""
    targets: list[str] = []

    def keep_label(m: re.Match) -> str:
        targets.append(m.group(2))
        return m.group(1)

    return LINK.sub(keep_label, text), targets


def resolve(doc_path: str, target: str) -> str:
    """상대 링크를 저장소 뿌리 기준 경로로 — 외부 주소는 그대로 둔다."""
    if "://" in target or target.startswith(("mailto:", "#")):
        return target
    path, _, fragment = target.partition("#")
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(doc_path), path))
    return f"{joined}#{fragment}" if fragment else joined
