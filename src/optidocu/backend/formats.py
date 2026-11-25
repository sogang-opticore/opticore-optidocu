"""File formats accepted for a new RFQ intake: the extension and the leading bytes must agree.

Which formats the product finally supports is still open (T6). This list decides only
what intake stores; reading PDF, XLSX or DOCX content belongs to the multi-format loader (1.1.3).
Keep `IntakeFormat` in schemas.py in step with this table.
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath


@dataclass(frozen=True)
class Format:
    name: str
    media_type: str


FORMATS = {
    ".eml": Format("email", "message/rfc822"),
    ".md": Format("markdown", "text/markdown"),
    ".pdf": Format("pdf", "application/pdf"),
    ".docx": Format("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ".xlsx": Format("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ".svg": Format("svg", "image/svg+xml"),
    ".hwp": Format("hwp", "application/x-hwp"),
    ".hwpx": Format("hwpx", "application/hwp+zip"),
}
SUPPORTED = ", ".join(FORMATS)


class FormatError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _text(content: bytes) -> str | None:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return None if "\x00" in text else text


def _zip_has(content: bytes, *parts: str) -> bool:
    # Only the zip directory is read; members are never extracted.
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return False
    return {"[Content_Types].xml", *parts} <= names


def _matches(format_name: str, content: bytes) -> bool:
    if format_name == "email":
        from email.parser import BytesHeaderParser
        headers = BytesHeaderParser().parsebytes(content)
        return any(headers.get(name) for name in ("Subject", "From", "To", "Message-ID"))
    if format_name == "pdf":
        return content.startswith(b"%PDF-")
    if format_name == "xlsx":
        return _zip_has(content, "xl/workbook.xml")
    if format_name == "docx":
        return _zip_has(content, "word/document.xml")
    if format_name == "hwp":      # 한글 5.0 = OLE 복합 문서
        return content.startswith(b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1")
    if format_name == "hwpx":     # OWPML zip — [Content_Types].xml 대신 mimetype · 본문 구역
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                names = set(archive.namelist())
        except (zipfile.BadZipFile, OSError, ValueError):
            return False
        return "Contents/section0.xml" in names
    text = _text(content)
    if format_name == "svg":
        return text is not None and "<svg" in text.lower()
    return text is not None


def check(filename: str, content: bytes) -> Format:
    """Return the detected format, or raise when the type is unsupported or the bytes disagree."""
    found = FORMATS.get(PurePosixPath(filename).suffix.lower())
    if found is None:
        raise FormatError("unsupported_format", f"지원하지 않는 파일 형식입니다. 지원 형식: {SUPPORTED}")
    if not _matches(found.name, content):
        raise FormatError("format_mismatch", f"파일 내용이 확장자({found.name}) 형식과 맞지 않습니다.")
    return found
