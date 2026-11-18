"""New RFQ intake accepts a file only when its extension and leading bytes agree."""

import io
import zipfile

import pytest

from optidocu.backend.formats import FormatError, check


def xlsx(*members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in members:
            archive.writestr(name, "<x/>")
    return buffer.getvalue()


WORKBOOK = xlsx("[Content_Types].xml", "xl/workbook.xml")


@pytest.mark.parametrize("filename, content, expected", [
    ("rfq.md", "# 견적요청서\n\n요청번호: B-TEST-001\n".encode(), "markdown"),
    ("rfq.MD", "﻿# BOM 이 있는 문서".encode(), "markdown"),
    ("rfq.pdf", b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n", "pdf"),
    ("quote.xlsx", WORKBOOK, "xlsx"),
    ("drawing.svg", b'<?xml version="1.0"?>\n<SVG xmlns="http://www.w3.org/2000/svg"/>', "svg"),
])
def test_matching_extension_and_content_are_accepted(filename, content, expected):
    assert check(filename, content).name == expected


@pytest.mark.parametrize("filename", ["rfq.hwp", "rfq.docx", "rfq.xls", "rfq.csv", "rfq", "rfq.pdf.exe"])
def test_unsupported_extensions_are_rejected(filename):
    with pytest.raises(FormatError) as raised:
        check(filename, b"%PDF-1.7\n")
    assert raised.value.code == "unsupported_format"
    assert ".md, .pdf, .xlsx, .svg" in raised.value.message


@pytest.mark.parametrize("filename, content", [
    ("rfq.pdf", "# 이름만 PDF".encode()),
    ("rfq.md", b"\xff\xfe\xfdbinary"),
    ("rfq.md", b"text with a \x00 byte"),
    ("quote.xlsx", b"PK\x03\x04 not really a zip"),
    ("quote.xlsx", xlsx("word/document.xml")),
    ("drawing.svg", b"<html><body>no drawing</body></html>"),
])
def test_content_that_disagrees_with_the_extension_is_rejected(filename, content):
    with pytest.raises(FormatError) as raised:
        check(filename, content)
    assert raised.value.code == "format_mismatch"
