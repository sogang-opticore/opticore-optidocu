"""한글(HWP 5.0 · HWPX) → Markdown 변환본 — 줄마다 원본 위치(몇 번째 문단 · 몇 번째 표의 몇 번째 행)를 단다.

Word 로더(`convert.render_docx`)와 같은 원본 위치 꼴을 쓴다 — 쪽은 글꼴 · 프로그램마다 달라지므로 문단 · 표 행으로 센다.

- HWPX(OWPML, zip · XML): `Contents/section*.xml` 을 차례대로 읽는다. 본문 문단(`hp:p`)의 글(`hp:t`), 문단 안의 표
  (`hp:tbl` → `hp:tr` → `hp:tc`)를 Markdown 표로. 개요 스타일(Outline N · 개요 N)은 `#` 제목.
- HWP 5.0(OLE 복합 문서): `FileHeader` 의 압축 · 암호 · 배포용 표시를 확인하고 `BodyText/Section*` 레코드를 읽는다.
  문단 글(HWPTAG_PARA_TEXT)의 제어 문자는 규격대로 건너뛰고(탭 → 빈칸), 표(`tbl ` 컨트롤)의 셀 문단은 셀 주소(행 · 열)로
  모아 Markdown 표로. 암호 · 배포용(DRM) 문서는 읽지 않는다(진단).
- 그림 · 머리말 · 꼬리말 · 각주는 본문이 아니라 읽지 않는다. 같은 바이트면 같은 변환본.
"""
from __future__ import annotations

import io
import re
import struct
import zipfile
import zlib
from xml.etree import ElementTree

from optidocu.ingestion.convert import MAX_DOCX_PART_BYTES, DocxLimitError, Origin, Rendered, _paragraph_line, _table


class HwpUnreadable(ValueError):
    """Encrypted or DRM-protected HWP: the original is kept, but its text is not read."""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _clean(text: str) -> str:
    return " ".join(text.split())


def _emit(out: Rendered, blocks: list[tuple], counters: dict) -> None:
    """blocks: ("p", text, heading_level) · ("table", rows) — 차례대로 변환본에 싣는다."""
    for block in blocks:
        if block[0] == "table":
            rows = [r for r in block[1] if any(r)]
            counters["table"] += 1
            if not rows:
                continue
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            origins = [Origin("table", table=counters["table"], row=i) for i in range(1, len(rows) + 1)]
            out.blank()
            if len(rows) < 2:
                out.add(_paragraph_line(" ".join(v for v in rows[0] if v)), origins[0])
            else:
                _table(out, [[v.replace("|", "\\|") for v in r] for r in rows], origins, lambda i: f"열 {i + 1}")
            out.blank()
            continue
        _, text, level = block
        text = _clean(text)
        if not text:
            continue
        counters["paragraph"] += 1
        origin = Origin("paragraph", paragraph=counters["paragraph"])
        out.blank()
        out.add(("#" * min(level, 6) + " " + text) if level else _paragraph_line(text), origin)
        out.blank()


# ---------------------------------------------------------------- HWPX


def _hwpx_part(archive: zipfile.ZipFile, name: str):
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_DOCX_PART_BYTES:
        raise DocxLimitError(f"{name} 가 너무 크다({info.file_size} 바이트)")
    data = archive.read(name)
    if b"<!DOCTYPE" in data[:2048].upper() or b"<!ENTITY" in data.upper():
        raise ValueError("DTD 가 있는 XML 은 읽지 않는다")
    return ElementTree.fromstring(data)


def _hwpx_outline_styles(header) -> dict[str, int]:
    levels = {}
    if header is None:
        return levels
    for node in header.iter():
        if _local(node.tag) != "style":
            continue
        for name in (node.get("engName") or "", node.get("name") or ""):
            match = re.fullmatch(r"(?:Outline|개요)\s*(\d)", name.strip(), re.I)
            if match:
                levels[node.get("id", "")] = int(match.group(1))
                break
    return levels


def _hwpx_text(node, parts: list[str]) -> None:
    """문단의 글 — 표 안 글은 표가 따로 읽으므로 건너뛴다."""
    for child in node:
        name = _local(child.tag)
        if name in {"tbl", "pic", "container", "ole", "equation", "header", "footer", "footNote", "endNote"}:
            continue
        if name == "t":
            parts.append(child.text or "")
            for inner in child:
                if _local(inner.tag) in {"tab", "lineBreak"}:
                    parts.append(" ")
                parts.append(inner.tail or "")
            continue
        _hwpx_text(child, parts)


def _hwpx_table(tbl) -> list[list[str]]:
    cells: dict[tuple[int, int], str] = {}
    spans: list[tuple[int, int, int, int]] = []
    for r_index, tr in enumerate(c for c in tbl if _local(c.tag) == "tr"):
        for c_index, tc in enumerate(c for c in tr if _local(c.tag) == "tc"):
            addr = next((n for n in tc if _local(n.tag) == "cellAddr"), None)
            span = next((n for n in tc if _local(n.tag) == "cellSpan"), None)
            row = int(addr.get("rowAddr", r_index)) if addr is not None else r_index
            col = int(addr.get("colAddr", c_index)) if addr is not None else c_index
            parts: list[str] = []
            for p in tc.iter():
                if _local(p.tag) == "p":
                    texts: list[str] = []
                    _hwpx_text(p, texts)
                    if "".join(texts).strip():
                        parts.append(_clean("".join(texts)))
            cells[row, col] = " ".join(parts)
            if span is not None:
                spans.append((row, col, int(span.get("rowSpan", 1)), int(span.get("colSpan", 1))))
    for row, col, rows, cols in spans:   # 병합 셀은 범위 전체에 같은 값(Word · Excel 로더와 같은 규칙)
        for r in range(row, row + rows):
            for c in range(col, col + cols):
                cells.setdefault((r, c), cells[row, col])
    if not cells:
        return []
    height = max(r for r, _ in cells) + 1
    width = max(c for _, c in cells) + 1
    return [[cells.get((r, c), "") for c in range(width)] for r in range(height)]


def _hwpx_blocks(section, outline: dict[str, int]) -> list[tuple]:
    blocks: list[tuple] = []
    for p in (c for c in section if _local(c.tag) == "p"):
        parts: list[str] = []
        _hwpx_text(p, parts)
        blocks.append(("p", "".join(parts), outline.get(p.get("styleIDRef", ""), 0)))
        for tbl in p.iter():
            if _local(tbl.tag) == "tbl":
                blocks.append(("table", _hwpx_table(tbl)))
    return blocks


def render_hwpx(content: bytes) -> Rendered:
    out = Rendered()
    counters = {"paragraph": 0, "table": 0}
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        sections = sorted((n for n in archive.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)),
                          key=lambda n: int(re.search(r"\d+", n.rsplit("/", 1)[1]).group()))
        if not sections:
            raise ValueError("HWPX 에 본문 구역(Contents/section*.xml)이 없다")
        outline = _hwpx_outline_styles(_hwpx_part(archive, "Contents/header.xml"))
        pictures = 0
        for name in sections:
            section = _hwpx_part(archive, name)
            pictures += sum(1 for n in section.iter() if _local(n.tag) == "pic")
            _emit(out, _hwpx_blocks(section, outline), counters)
            out.units.append(name.rsplit("/", 1)[1].removesuffix(".xml"))
    if pictures:
        out.notes.append(("image_not_read", None, f"그림 {pictures}개는 읽지 않았다(글만 변환)"))
    out.blank()
    return out


# ---------------------------------------------------------------- HWP 5.0 (binary)

_TAG_BEGIN = 0x10
PARA_HEADER, PARA_TEXT, CTRL_HEADER, LIST_HEADER, TABLE = (_TAG_BEGIN + 50, _TAG_BEGIN + 51, _TAG_BEGIN + 55,
                                                           _TAG_BEGIN + 56, _TAG_BEGIN + 61)
_CHAR_CONTROLS = {0, 10, 13, *range(24, 32)}          # 1 글자짜리 제어 문자
_INLINE_OR_EXTENDED = set(range(1, 24)) - {10, 13}    # 8 글자(제어 + 자료 6 + 제어)짜리 — 탭(9)은 빈칸으로


def records(data: bytes):
    """(tag, level, payload) — HWP 5.0 레코드 머리(32비트: 태그 10 · 수준 10 · 크기 12, 크기 0xFFF 면 다음 4바이트)."""
    pos = 0
    while pos + 4 <= len(data):
        (head,) = struct.unpack_from("<I", data, pos)
        pos += 4
        tag, level, size = head & 0x3FF, (head >> 10) & 0x3FF, (head >> 20) & 0xFFF
        if size == 0xFFF:
            (size,) = struct.unpack_from("<I", data, pos)
            pos += 4
        if pos + size > len(data):
            raise ValueError("HWP 레코드가 잘렸다")
        yield tag, level, data[pos:pos + size]
        pos += size


def para_text(payload: bytes) -> str:
    units = struct.unpack(f"<{len(payload) // 2}H", payload[:len(payload) // 2 * 2])
    out, i = [], 0
    while i < len(units):
        code = units[i]
        if code < 32:
            if code in _CHAR_CONTROLS:
                out.append(" " if code in {10, 24, 25, 30, 31} else "")
                i += 1
            else:
                out.append(" " if code == 9 else "")
                i += 8
            continue
        out.append(chr(code))
        i += 1
    text = "".join(out)
    # 서로게이트 쌍(한자 확장 등)을 되살린다
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace") if any(
        0xD800 <= ord(c) <= 0xDFFF for c in text) else text


_SKIP_CONTROLS = {b"daeh", b"toof", b"  nf", b"  ne"}   # 머리말 · 꼬리말 · 각주 · 미주(본문이 아니다)


def _table_block(table: dict) -> list[tuple]:
    blocks = [("p", " ".join(table["caption"]), 0)] if table["caption"] else []
    cells = table["cells"]
    if cells:
        height, width = max(r for r, _ in cells) + 1, max(c for _, c in cells) + 1
        blocks.append(("table", [[" ".join(cells.get((r, c), [])) for c in range(width)] for r in range(height)]))
    return blocks


def _hwp_blocks(section: bytes) -> list[tuple]:
    blocks: list[tuple] = []
    table: dict | None = None      # 표 컨트롤 하나 — 수준 · 셀 글 · 캡션
    skip: int | None = None        # 건너뛰는 컨트롤(머리말 등)의 수준
    for tag, level, payload in records(section):
        if skip is not None:
            if level > skip:
                continue
            skip = None
        if table is not None and level <= table["level"]:
            blocks.extend(_table_block(table))
            table = None
        if tag == CTRL_HEADER and payload[:4] in _SKIP_CONTROLS and table is None:
            skip = level
        elif tag == CTRL_HEADER and payload[:4] == b" lbt" and table is None:   # 'tbl ' 이 거꾸로 적힌다
            table = {"level": level, "cells": {}, "cell": None, "caption": [], "seen_table": False}
        elif tag == TABLE and table is not None and level == table["level"] + 1:
            table["seen_table"] = True
        elif tag == LIST_HEADER and table is not None and level == table["level"] + 1:
            if not table["seen_table"]:      # TABLE 레코드보다 앞의 문단 목록은 캡션이다
                table["cell"] = "caption"
            elif len(payload) >= 12:
                col, row = struct.unpack_from("<HH", payload, 8)
                table["cell"] = (row, col)
                table["cells"].setdefault((row, col), [])
        elif tag == PARA_TEXT:
            text = _clean(para_text(payload))
            if table is None:
                blocks.append(("p", text, 0))
            elif text and table["cell"] == "caption":
                table["caption"].append(text)
            elif text and table["cell"] is not None:      # 셀 안의 표 · 글상자 글도 바깥 셀에 모은다
                table["cells"][table["cell"]].append(text)
    if table is not None:
        blocks.extend(_table_block(table))
    return blocks


def render_hwp(content: bytes) -> Rendered:
    import olefile

    out = Rendered()
    counters = {"paragraph": 0, "table": 0}
    with olefile.OleFileIO(io.BytesIO(content)) as ole:
        header = ole.openstream("FileHeader").read()
        if not header.startswith(b"HWP Document File"):
            raise ValueError("HWP 5.0 문서 머리가 아니다")
        (properties,) = struct.unpack_from("<I", header, 36)
        if properties & 0b110:
            raise HwpUnreadable("암호가 걸렸거나 배포용(DRM) 문서다")
        compressed = bool(properties & 1)
        names = sorted((e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText" and re.fullmatch(r"Section\d+", e[1])),
                       key=lambda e: int(e[1][7:]))
        if not names:
            raise ValueError("HWP 에 본문 구역(BodyText/Section*)이 없다")
        for entry in names:
            raw = ole.openstream(entry).read()
            if compressed:
                inflate = zlib.decompressobj(-15)
                raw = inflate.decompress(raw, MAX_DOCX_PART_BYTES + 1)
                if len(raw) > MAX_DOCX_PART_BYTES:
                    raise DocxLimitError(f"{'/'.join(entry)} 가 너무 크다")
            _emit(out, _hwp_blocks(raw), counters)
            out.units.append(entry[1])
    out.blank()
    return out
