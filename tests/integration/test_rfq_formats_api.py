"""한글(HWP · HWPX) 접수와 SVG 도면 미리보기를 HTTP 로 — 시험 파일은 시험 때 짓는다."""
import pytest
from fastapi.testclient import TestClient

from optidocu.backend.app import create_app
from optidocu.backend.config import Settings
from optidocu.evaluation.formats import render

pytest.importorskip("olefile")
pytest.importorskip("cairosvg")

BLOCKS = [("p", "품번 K-210 의 초도품 치수검사 시편 수량을 회신해 주세요."),
          ("table", [["항목", "요청"], ["포장", "박스당 50개"]])]
SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="120"><title>DWG-K-210 Rev.C</title>'
       b'<text x="15" y="90">t=1.6</text></svg>')


@pytest.fixture
def client(tmp_path):
    storage = (tmp_path / "storage").resolve()
    with TestClient(create_app(Settings(tmp_path.resolve(), storage, f"sqlite:///{storage / 'state.sqlite3'}"))) as c:
        yield c


def test_hwp_and_hwpx_attachments_become_located_chunks(client):
    files = [("rfq", ("요청서.hwp", render("hwp", "견적 요청", BLOCKS), "application/x-hwp")),
             ("attachments", ("사양.hwpx", render("hwpx", "사양", BLOCKS), "application/hwp+zip")),
             ("attachments", ("drawing.svg", SVG, "image/svg+xml"))]
    created = client.post("/api/v1/rfqs", files=files)
    assert created.status_code == 201, created.text
    intake = created.json()
    assert [d["file_format"] for d in intake["documents"]] == ["hwp", "hwpx", "svg"]
    chunks = client.get(f"/api/v1/rfqs/{intake['id']}/chunks").json()
    by_doc = {d["document_id"]: d for d in chunks["documents"]}
    for document in intake["documents"][:2]:
        assert by_doc[document["id"]]["status"] == "processed"
        located = [c for c in chunks["chunks"] if c["document_id"] == document["id"]]
        row = next(c for c in located if "박스당 50개" in c["chunk"]["text"])
        assert [{k: v for k, v in o.items() if v is not None} for o in row["origins"]] == [{"kind": "table", "table": 1, "row": 2}]
        sentence = next(c for c in located if "K-210" in c["chunk"]["text"])
        assert sentence["origins"][0]["kind"] == "paragraph"
        rendered = client.get(f"/api/v1/rfqs/{intake['id']}/documents/{document['id']}/rendered")
        assert rendered.status_code == 200 and "박스당 50개" in rendered.text


def test_svg_drawing_preview_and_text_positions(client):
    created = client.post("/api/v1/rfqs", files=[("rfq", ("drawing.svg", SVG, "image/svg+xml"))]).json()
    document = created["documents"][0]["id"]
    base = f"/api/v1/rfqs/{created['id']}/documents/{document}/drawing"
    meta = client.get(base)
    assert meta.status_code == 200, meta.text
    info = meta.json()
    assert (info["width"], info["height"]) == (300, 120) and info["source_sha256"] == created["documents"][0]["sha256"]
    assert [(n["text"], n["x"], n["y"]) for n in info["text_nodes"]] == [("DWG-K-210 Rev.C", None, None),
                                                                         ("t=1.6", 15.0, 90.0)]
    png = client.get(base + ".png")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert png.content.startswith(b"\x89PNG") and png.headers["etag"] == f'"{info["png_sha256"]}"'
    assert client.get(base + ".png").content == png.content                  # 보관본을 다시 쓴다


def test_preview_is_only_for_svg(client):
    created = client.post("/api/v1/rfqs", files=[("rfq", ("rfq.md", b"# RFQ\n\nCheck.\n", "text/markdown"))]).json()
    response = client.get(f"/api/v1/rfqs/{created['id']}/documents/{created['documents'][0]['id']}/drawing")
    assert response.status_code == 409 and response.json()["error"]["code"] == "drawing_not_svg"
