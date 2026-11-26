"""한글(HWP 5.0 · HWPX) 로더 — 시험 파일은 시험 때 짓는다(optidocu.evaluation.formats)."""
import struct
import zipfile
import io

import pytest

from optidocu.backend.formats import FormatError, check
from optidocu.evaluation.formats import FORMATS, compound_file, render, to_hwp
from optidocu.ingestion.hwp import para_text, render_hwp, render_hwpx
from optidocu.ingestion.upload import UploadFile, load_upload

pytest.importorskip("olefile")

BLOCKS = [("h", "검사 기준", 1), ("p", "초도품 치수검사 시편은 로트당 5개로 한다."),
          ("table", [["항목", "값"], ["시편 수", "5개"], ["성적서 | 제출", "출하 3영업일 전"]]),
          ("p", "도금은 외주로 처리한다.")]


def _lines(rendered):
    return [(line, origin) for line, origin in zip(rendered.lines, rendered.origins) if line]


@pytest.mark.parametrize("fmt", ["hwp", "hwpx"])
def test_paragraphs_and_table_rows_keep_their_position(fmt):
    data = render(fmt, "품질기준 QS-12", BLOCKS)
    rendered = (render_hwp if fmt == "hwp" else render_hwpx)(data)
    lines = _lines(rendered)
    texts = [line for line, _ in lines]
    assert "초도품 치수검사 시편은 로트당 5개로 한다." in texts
    row = next((line, o) for line, o in lines if line.startswith("| 시편 수"))
    assert row[1].kind == "table" and row[1].table == 1 and row[1].row == 2
    assert any(line == "| 성적서 \\| 제출 | 출하 3영업일 전 |" for line in texts)    # 칸 안의 | 는 막는다
    plating = next(o for line, o in lines if line.startswith("도금"))
    assert plating.kind == "paragraph" and plating.paragraph == 4      # 제목 · 장 제목 · 문단 · (표만 든 문단은 세지 않는다) · 이 문단
    if fmt == "hwpx":
        assert "# 검사 기준" in texts                                         # 개요 1 스타일 → 제목
    assert (render_hwp if fmt == "hwp" else render_hwpx)(data).lines == rendered.lines   # 같은 바이트 → 같은 변환본


def test_every_format_yields_the_same_sentence_with_its_own_locator():
    seen = {}
    for fmt in FORMATS:
        data = render(fmt, "품질기준 QS-12", BLOCKS)
        found = check("doc." + fmt, data)
        loaded = load_upload(UploadFile("D1", "doc." + fmt, found.name, data))
        assert loaded.status == "processed", (fmt, loaded.reason, loaded.detail)
        chunk = next(c for c in loaded.located if "로트당 5개" in c.chunk.text)
        seen[fmt] = chunk.origins[0].kind
        assert render(fmt, "품질기준 QS-12", BLOCKS) == data                      # 생성기도 결정적
    assert seen == {"md": "lines", "pdf": "page", "xlsx": "cells", "docx": "paragraph", "hwpx": "paragraph",
                    "hwp": "paragraph"}


def test_format_detection_requires_matching_bytes():
    assert check("a.hwp", to_hwp("t", BLOCKS)).name == "hwp"
    assert check("a.hwpx", render("hwpx", "t", BLOCKS)).name == "hwpx"
    with pytest.raises(FormatError):
        check("a.hwp", b"plain text")
    with pytest.raises(FormatError):
        check("a.hwpx", render("docx", "t", BLOCKS))


def test_protected_hwp_is_reported_not_read():
    data = to_hwp("t", BLOCKS)
    import olefile

    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        header = bytearray(ole.openstream("FileHeader").read())
        body = {path: ole.openstream(path).read() for path in ("DocInfo", "BodyText/Section0")}
    struct.pack_into("<I", header, 36, 0b011)            # 압축 + 암호
    protected = compound_file({"FileHeader": bytes(header), **body})
    loaded = load_upload(UploadFile("D2", "secret.hwp", "hwp", protected))
    assert (loaded.status, loaded.reason) == ("failed", "hwp_protected")


def test_para_text_skips_controls_and_keeps_tabs_as_spaces():
    units = [ord(c) for c in "가"] + [9, 0, 0, 0, 0, 0, 0, 9] + [ord("나"), 11, 1, 2, 3, 4, 5, 6, 11, ord("다"), 13]
    assert para_text(struct.pack(f"<{len(units)}H", *units)) == "가 나다"


def test_hwpx_rejects_dtd_and_missing_body():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Contents/section0.xml", '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>')
    with pytest.raises(ValueError):
        render_hwpx(buffer.getvalue())
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("mimetype", "application/hwp+zip")
    with pytest.raises(ValueError):
        render_hwpx(empty.getvalue())
