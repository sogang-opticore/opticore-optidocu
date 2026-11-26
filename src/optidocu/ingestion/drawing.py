"""SVG 도면 → PNG 미리보기와 글자 노드 좌표(1.1.1 「SVG 도면 이미지화」).

도면은 조각(청크)을 만들지 않는다(1.1.2 규칙 그대로). 대신
- 사람이 원본을 열지 않고도 볼 수 있게 PNG 로 그려 출처 정보(원본 SHA-256 · 그린 도구 판 · 크기)와 함께 돌려주고,
- A1 이 읽는 글자 노드(title · desc · text)마다 몇 번째 노드인지와 도면 좌표(x · y)를 붙여, 요구 추출의 인용이
  도면 어느 자리를 가리키는지 되짚을 수 있게 한다.

보안: DTD · 엔티티가 든 SVG, gzip 으로 감싼 SVG(svgz)는 그리지 않는다. 외부 파일 · 주소는 읽지 않는다(cairosvg 의
`unsafe=False` 기본 가져오기 — data: 만). 그림 크기는 긴 변 `MAX_PIXELS` 로 줄인다.
"""
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET

RENDERER = "cairosvg-png-1"
MAX_PIXELS = 2400
_LENGTH = re.compile(r"^\s*([0-9.]+)\s*(px|pt|mm|cm|in)?\s*$")
_PER_PX = {None: 1.0, "px": 1.0, "pt": 96 / 72, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0}


class DrawingError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _unsafe(data: bytes) -> bool:
    head = data.lower()
    return data[:2] == b"\x1f\x8b" or b"<!doctype" in head or b"<!entity" in head


def _root(data: bytes):
    if _unsafe(data):
        raise DrawingError("drawing_unsafe", "DTD · 엔티티 · 압축이 든 SVG 는 읽지 않습니다.")
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise DrawingError("drawing_unreadable", "SVG 를 읽을 수 없습니다.") from None


def _number(value: str | None) -> float | None:
    if not value:
        return None
    match = re.match(r"\s*([-+]?[0-9]*\.?[0-9]+)", value)
    return round(float(match.group(1)), 2) if match else None


def text_nodes(data: bytes) -> list[dict]:
    """글자 노드 — ordinal 은 문서 전체 노드 차례(1부터, A1 의 `#svg-<n>` 조각 ID 와 같은 번호)."""
    try:
        root = _root(data)
    except DrawingError:
        return []
    nodes = []
    for ordinal, node in enumerate(root.iter(), 1):
        tag = node.tag.rsplit("}", 1)[-1]
        if tag not in {"title", "text", "desc"}:
            continue
        text = " ".join("".join(node.itertext()).split())
        if not text:
            continue
        x, y = _number(node.get("x")), _number(node.get("y"))
        if x is None and tag == "text":            # <text><tspan x=..> 꼴
            span = next((c for c in node if c.tag.rsplit("}", 1)[-1] == "tspan"), None)
            if span is not None:
                x, y = _number(span.get("x")), _number(span.get("y"))
        nodes.append({"ordinal": ordinal, "tag": tag, "text": text, "x": x, "y": y})
    return nodes


def _size(root) -> tuple[float | None, float | None]:
    def length(value):
        match = _LENGTH.match(value or "")
        return float(match.group(1)) * _PER_PX[match.group(2)] if match else None

    width, height = length(root.get("width")), length(root.get("height"))
    if width is None or height is None:
        box = [float(v) for v in re.split(r"[\s,]+", (root.get("viewBox") or "").strip()) if v][2:4]
        if len(box) == 2 and box[0] > 0 and box[1] > 0:
            width, height = width or box[0], height or box[1]
    return width, height


def render_png(data: bytes, max_pixels: int = MAX_PIXELS) -> dict:
    """PNG 바이트와 출처 정보. 같은 바이트면 같은 그림."""
    root = _root(data)
    width, height = _size(root)
    options = {}
    if width and height:
        scale = min(1.0, max_pixels / max(width, height))
        options = {"output_width": max(1, round(width * scale)), "output_height": max(1, round(height * scale))}
    else:
        options = {"output_width": max_pixels}
    try:
        import cairosvg
    except ImportError:
        raise DrawingError("renderer_unavailable", "도면 그리기 도구(cairosvg)가 설치되지 않았습니다.") from None
    try:
        png = cairosvg.svg2png(bytestring=data, unsafe=False, background_color="white", **options)
    except Exception as exc:            # 손상된 도면은 그 도면만 실패한다
        raise DrawingError("drawing_unreadable", f"SVG 를 그리지 못했습니다({type(exc).__name__}).") from None
    w, h = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    return {"png": png, "width": w, "height": h, "renderer": RENDERER,
            "source_sha256": hashlib.sha256(data).hexdigest(), "png_sha256": hashlib.sha256(png).hexdigest()}
