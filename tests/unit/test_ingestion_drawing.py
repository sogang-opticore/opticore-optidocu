"""SVG 도면 이미지화 — PNG 미리보기 · 글자 노드 좌표 · 외부 자원 차단."""
import hashlib

import pytest

from optidocu.ingestion.drawing import DrawingError, render_png, text_nodes

pytest.importorskip("cairosvg")

SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200"><title>DWG-K-210 Rev.C</title>'
       b'<rect x="10" y="10" width="300" height="120" fill="none" stroke="black"/>'
       b'<text x="20" y="150">t=1.6 \xc2\xb10.05</text><text><tspan x="200" y="180">Rev.<tspan>C</tspan></tspan></text>'
       b'</svg>')


def test_png_preview_has_size_and_provenance():
    drawn = render_png(SVG)
    assert drawn["png"].startswith(b"\x89PNG") and (drawn["width"], drawn["height"]) == (400, 200)
    assert drawn["source_sha256"] == hashlib.sha256(SVG).hexdigest()
    assert drawn["png_sha256"] == hashlib.sha256(drawn["png"]).hexdigest()
    assert render_png(SVG)["png_sha256"] == drawn["png_sha256"]            # 같은 바이트 → 같은 그림


def test_large_drawing_is_scaled_down():
    big = SVG.replace(b'width="400" height="200"', b'width="40cm" height="10cm"')
    drawn = render_png(big, max_pixels=800)
    assert drawn["width"] == 800 and drawn["height"] == 200


def test_text_nodes_carry_ordinal_and_coordinates():
    nodes = text_nodes(SVG)
    assert [(n["tag"], n["text"]) for n in nodes] == [("title", "DWG-K-210 Rev.C"), ("text", "t=1.6 ±0.05"),
                                                       ("text", "Rev.C")]
    assert (nodes[1]["x"], nodes[1]["y"]) == (20.0, 150.0) and (nodes[2]["x"], nodes[2]["y"]) == (200.0, 180.0)
    assert nodes[0]["ordinal"] == 2 and nodes[0]["x"] is None


@pytest.mark.parametrize("data", [
    b'<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg><text>&x;</text></svg>',
    b"\x1f\x8b\x08\x00compressed",
    b"<svg><text>broken",
])
def test_unsafe_or_broken_svg_is_refused(data):
    with pytest.raises(DrawingError):
        render_png(data)
    assert text_nodes(data) == []


def test_external_image_is_not_fetched(tmp_path):
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"not an image")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="50" '
           f'height="50"><image xlink:href="file://{secret}" width="50" height="50"/></svg>').encode()
    drawn = render_png(svg)                  # 그림은 나오되 외부 파일은 읽지 않는다(빈 자리)
    assert drawn["width"] == 50
