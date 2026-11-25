"""업로드 문서 → 원본 위치가 붙은 조각 · 문서 사이 관계(1.1.3 다형식 로더 · 신규 RFQ 접수 쪽).

패킷이 아니라 신규 RFQ 접수에 올린 파일을 읽는다. 기존 Markdown 처리(머리말 · 분할 규칙)를 그대로 쓴다.
- Markdown: 원문 줄 그대로 머리말을 읽고 본문을 나눈다 — 조각의 줄 범위가 곧 원문 위치다(origin kind lines).
- PDF · Excel · Word: `convert` 의 Markdown 변환본을 같은 분할기로 나누고, 조각의 줄 범위를 원본 위치(쪽 · 셀 ·
  문단 · 표 행)로 되짚는다.
- SVG: 1.1.2 와 같이 조각을 만들지 않는다(건너뜀 svg_drawing).

조각은 공통 구조 0.2 의 `Chunk` 다. 문서 키는 접수 문서마다 `INTAKE/<문서 ID>/1` — 외부 RFQ 의 ID 꼴(T3-2)이
정해지기 전의 임시 꼴이다. 조각의 줄 범위는 PDF · Excel · Word 면 변환본의 줄이고, 원본 위치는 조각과 함께 따로 돌려준다.

관계: 한 문서의 조각이 같은 접수의 다른 파일을 가리키면 이어 준다 — Markdown 링크(link) · 파일 이름 언급(filename_mention).
파일 이름 꼴(확장자가 붙은 이름)인데 같은 접수에 없는 파일은 mentioned_not_uploaded 로 남긴다(없는 첨부일 수 있다).
"""

from __future__ import annotations

import posixpath
import re
import unicodedata
from dataclasses import dataclass, field

from optidocu.contracts.documents import Chunk, DocRef, LineSpan
from optidocu.ingestion.build import doc_lines
from optidocu.ingestion.convert import (DocxLimitError, Origin, Rendered, WorkbookLimitError, render_docx, render_pdf,
                                        render_xlsx)
from optidocu.ingestion.hwp import HwpUnreadable, render_hwp, render_hwpx
from optidocu.ingestion.mail import render_mail
from optidocu.ingestion.header import parse_header
from optidocu.ingestion.splitter import MAX_CHARS, Piece, split_body

LOADER_VERSION = "upload-5"     # 결과가 달라지는 변경이면 올린다(접수 조각 캐시의 이름에 들어간다) · 3: 메일 첨부 진단 · 4: Word · 5: 한글
WORLD = "INTAKE"
REVISION = "1"
# 확장자가 붙은 파일 이름. 빈칸 없는 이름만 잡고, 확장자 뒤에 한글 조사가 붙어도 된다(drawing.pdf와).
# 괄호는 이름 가운데에만(도면(최종).pdf) — 「(drawing.pdf)」의 여는 괄호는 이름이 아니다.
FILE_NAME = re.compile(
    r"[0-9A-Za-z가-힣_-][0-9A-Za-z가-힣_.()\[\]-]*\."
    r"(?:pdf|xlsx|xlsm|xls|csv|docx|doc|hwpx|hwp|pptx|ppt|dwg|dxf|step|stp|iges|igs|zip|md|svg|png|jpeg|jpg)(?![0-9A-Za-z])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class UploadFile:
    document_id: str
    filename: str
    file_format: str          # markdown · pdf · docx · xlsx · svg · email · hwp · hwpx (backend.formats 가 확인한 형식)
    content: bytes


@dataclass(frozen=True)
class Located:
    chunk: Chunk
    origins: tuple[Origin, ...]   # Markdown 은 원문 줄 범위 하나, PDF · Excel · Word 는 쪽 · 셀 · 문단 · 표 행


@dataclass
class LoadedUpload:
    document_id: str
    filename: str
    status: str = "processed"     # processed · skipped · failed
    reason: str | None = None
    detail: str = ""
    title: str = ""
    header: dict[str, str] = field(default_factory=dict)
    rendered: str | None = None   # PDF · Excel · Word · 메일의 Markdown 변환본(조각의 줄 범위가 가리키는 글)
    units: list[str] = field(default_factory=list)
    located: list[Located] = field(default_factory=list)
    notes: list[tuple[str, Origin | None, str]] = field(default_factory=list)


@dataclass(frozen=True)
class Relation:
    kind: str                     # link · filename_mention · mentioned_not_uploaded
    from_document_id: str
    chunk_id: str
    to_document_id: str | None
    matched: str


def _lines(start: int, end: int) -> Origin:
    return Origin("lines", lines=str(LineSpan(start=start, end=end)))


def _merge(origins: list[Origin]) -> tuple[Origin, ...]:
    """조각이 걸친 원본 위치 — PDF 는 쪽마다 상자를 하나로 합치고, Excel 은 행 범위를 차례대로 남긴다."""
    out: list[Origin] = []
    for o in origins:
        last = out[-1] if out else None
        if last and o.kind == "page" and last.kind == "page" and last.page == o.page and last.bbox and o.bbox:
            a, b = last.bbox, o.bbox
            out[-1] = Origin("page", page=o.page, bbox=(min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])))
        elif o not in out:
            out.append(o)
    return tuple(out)


def _span_origin(rendered: Rendered, start: int, end: int) -> Origin | None:
    merged = _merge([o for o in rendered.origins[start - 1:end] if o])
    return merged[0] if merged else None


def _located(doc: DocRef, pieces: list[Piece], origins_of) -> list[Located]:
    return [Located(Chunk.make(doc, LineSpan(start=p.start, end=p.end), kind=p.kind, section=list(p.section), text=p.text,
                               table_header=list(p.table_header) if p.table_header is not None else None,
                               refs=list(p.refs)), origins_of(p))
            for p in pieces]


def load_upload(item: UploadFile, max_chars: int = MAX_CHARS) -> LoadedUpload:
    doc = DocRef(world_id=WORLD, doc_id=item.document_id, doc_revision=REVISION)
    # Links resolve against this virtual folder, so a relative link names a sibling upload by its file name.
    path = f"intake/{item.filename}"
    out = LoadedUpload(item.document_id, item.filename)
    if item.file_format == "svg":
        out.status, out.reason, out.detail = "skipped", "svg_drawing", "도면(SVG)에서는 조각을 만들지 않는다"
        return out
    if item.file_format == "markdown":
        lines = doc_lines(item.content.decode("utf-8-sig"))
        header = parse_header(lines)
        out.title, out.header = header.title, dict(header.fields)
        pieces, stats = split_body(lines, header.end_line, path, max_chars)
        out.located = _located(doc, pieces, lambda p: (_lines(p.start, p.end),))
        out.notes = [(code, _lines(s, e) if s else None, detail) for code, s, e, detail in [*header.notes, *stats.notes]]
        return out
    render = {"pdf": render_pdf, "docx": render_docx, "xlsx": render_xlsx, "email": render_mail,
              "hwp": render_hwp, "hwpx": render_hwpx}.get(item.file_format)
    if render is None:
        out.status, out.reason, out.detail = "failed", "unsupported_format", f"{item.file_format} 로더가 없다"
        return out
    try:
        rendered = render(item.content)
    except WorkbookLimitError as exc:
        out.status, out.reason, out.detail = "failed", "xlsx_limit_exceeded", str(exc)
        return out
    except DocxLimitError as exc:
        out.status, out.reason, out.detail = "failed", "docx_limit_exceeded", str(exc)
        return out
    except HwpUnreadable as exc:
        out.status, out.reason, out.detail = "failed", "hwp_protected", str(exc)
        return out
    except ImportError:
        out.status, out.reason, out.detail = "failed", "loader_unavailable", "PDF · Excel · 한글 로더 패키지가 설치되지 않았다"
        return out
    except Exception as exc:      # A damaged or encrypted file fails alone; the rest of the intake is still read.
        out.status, out.reason = "failed", "unreadable"
        out.detail = f"{item.file_format} 파일을 읽지 못했다({type(exc).__name__})"
        return out
    out.rendered = "\n".join(rendered.lines) + "\n"
    out.units = list(rendered.units)
    pieces, stats = split_body(rendered.lines, 0, path, max_chars)
    out.located = _located(doc, pieces, lambda p: _merge([o for o in rendered.origins[p.start - 1:p.end] if o]))
    out.notes = list(rendered.notes) + [(code, _span_origin(rendered, s, e) if s else None, detail)
                                        for code, s, e, detail in stats.notes]
    return out


def filename_key(name: str) -> str:
    return unicodedata.normalize("NFC", name.casefold())


def relations(loaded: list[LoadedUpload]) -> list[Relation]:
    """같은 접수 안의 문서 사이 관계 — 조각이 다른 업로드 파일을 링크하거나 이름으로 언급하는가."""
    # Older intakes may contain colliding names. Keep them known but unresolved.
    names: dict[str, str | None] = {}
    for document in loaded:
        name = filename_key(document.filename)
        names[name] = None if name in names else document.document_id
    found: list[Relation] = []
    for d in loaded:
        for located in d.located:
            chunk = located.chunk
            for ref in chunk.refs:
                target = names.get(filename_key(posixpath.basename(ref.partition("#")[0])))
                if target and target != d.document_id:
                    found.append(Relation("link", d.document_id, chunk.chunk_id, target, ref))
            text = filename_key(chunk.text)
            mentioned = [name for name in names if name in text]
            for name in mentioned:
                if names[name] and names[name] != d.document_id:
                    found.append(Relation("filename_mention", d.document_id, chunk.chunk_id, names[name], name))
            for match in FILE_NAME.finditer(unicodedata.normalize("NFC", chunk.text)):
                name = filename_key(match.group(0))
                stem = name.rsplit(".", 1)[0]
                # A match that is (the tail of) an uploaded name, e.g. inside "견적 요청서.pdf", is not missing.
                # A stem without any letter ("2.md" cut from "spec 2.md") is too likely a fragment to report.
                if any(known.endswith(name) for known in mentioned) or name in names or not re.search(r"[^\W\d_]", stem):
                    continue
                found.append(Relation("mentioned_not_uploaded", d.document_id, chunk.chunk_id, None, match.group(0)))
    unique: list[Relation] = []
    for r in found:
        if r not in unique:
            unique.append(r)
    return unique
