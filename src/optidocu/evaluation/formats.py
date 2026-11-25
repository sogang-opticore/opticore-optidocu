"""같은 내용을 여러 형식(Markdown · PDF · Excel · Word · HWPX · HWP)으로 짓는 시험 · 평가용 생성기.

형식 편향 평가(같은 글을 형식만 바꿔 넣었을 때 같은 답과 같은 근거가 나오는가)와 로더 시험에 쓴다. 원본 형식 파일은
저장소에 두지 않으므로(자료 관리 기준) 쓸 때마다 짓는다. 같은 입력이면 같은 바이트(시각 · 무작위 값을 넣지 않는다).

블록 = ("h", 글, 수준) 제목 · ("p", 글) 문단 · ("table", [[칸, …], …]) 첫 행이 머리행인 표.
HWP 는 한글 5.0 규격(OLE 복합 문서 · 압축 레코드)대로 최소 구성(FileHeader · DocInfo · BodyText/Section0)을 짓는다.
"""
from __future__ import annotations

import io
import struct
import zipfile
import zlib
from xml.sax.saxutils import escape

Block = tuple

FORMATS = ("md", "pdf", "xlsx", "docx", "hwpx", "hwp")


def to_markdown(title: str, blocks: list[Block]) -> bytes:
    lines = [f"# {title}", ""]
    for block in blocks:
        if block[0] == "h":
            lines += ["#" * min(block[2] + 1, 6) + " " + block[1], ""]
        elif block[0] == "p":
            lines += [block[1], ""]
        elif block[0] == "table":
            rows = [[c.replace("|", "\\|") for c in r] for r in block[1]]
            lines.append("| " + " | ".join(rows[0]) + " |")
            lines.append("|" + " --- |" * len(rows[0]))
            lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
            lines.append("")
    return ("\n".join(lines).rstrip() + "\n").encode()


def to_pdf(title: str, blocks: list[Block]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    pdfmetrics.registerFont(UnicodeCIDFont("HYGothic-Medium"))
    body = ParagraphStyle("ko", fontName="HYGothic-Medium", fontSize=10, leading=14)
    head = ParagraphStyle("ko-h", parent=body, fontSize=13, leading=18)
    story = [Paragraph(escape(title), head), Spacer(1, 10)]
    for block in blocks:
        if block[0] == "h":
            story += [Paragraph(escape(block[1]), head), Spacer(1, 6)]
        elif block[0] == "p":
            story += [Paragraph(escape(block[1]), body), Spacer(1, 6)]
        elif block[0] == "table":
            table = Table([[Paragraph(escape(c), body) for c in r] for r in block[1]])
            table.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "HYGothic-Medium"),
                                       ("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
            story += [table, Spacer(1, 6)]
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, title="doc", author="doc", creator="doc", producer="doc",
                      invariant=1).build(story)
    return buffer.getvalue()


def to_xlsx(title: str, blocks: list[Block]) -> bytes:
    """문단 · 제목은 시트 「본문」의 행으로, 표는 표마다 시트 하나(첫 행 = 머리행)로."""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "본문"
    sheet.append(["항목", "내용"])
    sheet.append(["제목", title])
    tables = 0
    for block in blocks:
        if block[0] in {"h", "p"}:
            sheet.append(["제목" if block[0] == "h" else "문단", block[1]])
        elif block[0] == "table":
            tables += 1
            extra = book.create_sheet(f"표{tables}")
            for row in block[1]:
                extra.append(list(row))
    buffer = io.BytesIO()
    book.save(buffer)
    # openpyxl 은 저장 시각을 문서 속성에 넣는다 — 고정해 같은 입력이면 같은 바이트가 되게 한다.
    return _fixed_zip(buffer.getvalue(), {"docProps/core.xml": _CORE})


_CORE = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
         '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
         'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>doc</dc:title></cp:coreProperties>')


def _fixed_zip(content: bytes, replace: dict[str, str]) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(content))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            data = replace.get(info.filename, None)
            fixed = zipfile.ZipInfo(info.filename, date_time=(2026, 1, 1, 0, 0, 0))
            fixed.compress_type = zipfile.ZIP_DEFLATED
            target.writestr(fixed, data.encode() if data is not None else source.read(info.filename))
    return out.getvalue()


def _zip(parts: list[tuple[str, str | bytes]], stored_first: str | None = None) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED if name == stored_first else zipfile.ZIP_DEFLATED
            archive.writestr(info, data if isinstance(data, bytes) else data.encode())
    return out.getvalue()


_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def to_docx(title: str, blocks: list[Block]) -> bytes:
    def paragraph(text, style=None):
        props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        return f"<w:p>{props}<w:r><w:t xml:space=\"preserve\">{escape(text)}</w:t></w:r></w:p>"

    body = [paragraph(title, "Title")]
    for block in blocks:
        if block[0] == "h":
            body.append(paragraph(block[1], f"Heading{min(block[2], 6)}"))
        elif block[0] == "p":
            body.append(paragraph(block[1]))
        elif block[0] == "table":
            rows = "".join("<w:tr>" + "".join(f"<w:tc>{paragraph(c)}</w:tc>" for c in r) + "</w:tr>" for r in block[1])
            body.append(f"<w:tbl>{rows}</w:tbl>")
    styles = "".join(f'<w:style w:type="paragraph" w:styleId="Heading{i}"><w:name w:val="heading {i}"/></w:style>'
                     for i in range(1, 7)) + '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>'
    return _zip([
        ("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
         'package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
         'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/'
         'document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
         '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.'
         'wordprocessingml.styles+xml"/></Types>'),
        ("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
         'package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
         '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'),
        ("word/_rels/document.xml.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.'
         'openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.'
         'org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>'),
        ("word/document.xml", f'<?xml version="1.0" encoding="UTF-8"?><w:document {_W}><w:body>{"".join(body)}'
                              f'</w:body></w:document>'),
        ("word/styles.xml", f'<?xml version="1.0" encoding="UTF-8"?><w:styles {_W}>{styles}</w:styles>'),
    ])


_HP = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section"'
_HH = 'xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head"'


def to_hwpx(title: str, blocks: list[Block]) -> bytes:
    def paragraph(text, style="0"):
        return f'<hp:p styleIDRef="{style}"><hp:run><hp:t>{escape(text)}</hp:t></hp:run></hp:p>'

    body = [paragraph(title)]
    for block in blocks:
        if block[0] == "h":
            body.append(paragraph(block[1], str(min(block[2], 6))))
        elif block[0] == "p":
            body.append(paragraph(block[1]))
        elif block[0] == "table":
            rows = []
            for r, row in enumerate(block[1]):
                cells = "".join(f'<hp:tc><hp:subList>{paragraph(c)}</hp:subList><hp:cellAddr colAddr="{c_i}" '
                                f'rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>'
                                for c_i, c in enumerate(row))
                rows.append(f"<hp:tr>{cells}</hp:tr>")
            body.append(f'<hp:p styleIDRef="0"><hp:run><hp:tbl rowCnt="{len(block[1])}" colCnt="{len(block[1][0])}">'
                        f'{"".join(rows)}</hp:tbl></hp:run></hp:p>')
    styles = '<hh:style id="0" type="PARA" name="바탕글" engName="Normal"/>' + "".join(
        f'<hh:style id="{i}" type="PARA" name="개요 {i}" engName="Outline {i}"/>' for i in range(1, 7))
    return _zip([
        ("mimetype", "application/hwp+zip"),
        ("version.xml", '<?xml version="1.0" encoding="UTF-8"?><hv:HCFVersion xmlns:hv="http://www.hancom.co.kr/hwpml/'
                        '2011/version" major="5" minor="1"/>'),
        ("Contents/header.xml", f'<?xml version="1.0" encoding="UTF-8"?><hh:head {_HH}><hh:refList><hh:styles>{styles}'
                                f'</hh:styles></hh:refList></hh:head>'),
        ("Contents/section0.xml", f'<?xml version="1.0" encoding="UTF-8"?><hs:sec {_HP}>{"".join(body)}</hs:sec>'),
    ], stored_first="mimetype")


# ---------------------------------------------------------------- HWP 5.0


def _record(tag: int, level: int, payload: bytes) -> bytes:
    if len(payload) < 0xFFF:
        return struct.pack("<I", tag | (level << 10) | (len(payload) << 20)) + payload
    return struct.pack("<II", tag | (level << 10) | (0xFFF << 20), len(payload)) + payload


def _paragraph_records(text: str, level: int, controls: str = "") -> bytes:
    from optidocu.ingestion.hwp import PARA_HEADER, PARA_TEXT

    units = controls + text + "\r"
    data = units.encode("utf-16-le")
    header = struct.pack("<IIHBBHHHI", len(data) // 2, 0, 0, 0, 0, 1, 0, 1, 0)
    return _record(PARA_HEADER, level, header) + _record(PARA_TEXT, level + 1, data)


def _hwp_section(title: str, blocks: list[Block]) -> bytes:
    from optidocu.ingestion.hwp import CTRL_HEADER, LIST_HEADER, TABLE

    table_char = "\x0b" + " lbt".encode("ascii").decode("utf-16-le") + "\x00\x00\x00\x00" + "\x0b"   # 확장 제어 8글자
    out = [_paragraph_records(title, 0)]
    for block in blocks:
        if block[0] in {"h", "p"}:
            out.append(_paragraph_records(block[1], 0))
        elif block[0] == "table":
            rows = block[1]
            out.append(_paragraph_records("", 0, controls=table_char))
            out.append(_record(CTRL_HEADER, 1, b" lbt" + bytes(40)))
            out.append(_record(TABLE, 2, struct.pack("<IHH", 0, len(rows), len(rows[0])) + bytes(18)))
            for r, row in enumerate(rows):
                for c, value in enumerate(row):
                    out.append(_record(LIST_HEADER, 2, struct.pack("<hHIHHHH", 1, 0, 0, c, r, 1, 1) + bytes(22)))
                    out.append(_paragraph_records(value, 2))
    return b"".join(out)


def _deflate(data: bytes) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    return compressor.compress(data) + compressor.flush()


def to_hwp(title: str, blocks: list[Block]) -> bytes:
    header = b"HWP Document File".ljust(32, b"\0") + struct.pack("<II", 0x05000300, 1)   # 판 5.0.3.0 · 압축
    header = header.ljust(256, b"\0")
    doc_info = _deflate(_record(0x10, 0, bytes(26)))                                    # HWPTAG_DOCUMENT_PROPERTIES
    return compound_file({"FileHeader": header, "DocInfo": doc_info,
                          "BodyText/Section0": _deflate(_hwp_section(title, blocks))})


# ---------------------------------------------------------------- OLE 복합 문서(CFB v3) 쓰기

_FREE, _END, _FAT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD
_NONE = 0xFFFFFFFF


def compound_file(streams: dict[str, bytes]) -> bytes:
    """경로(「저장소/스트림」 한 단계까지) → 바이트. 4096 바이트 미만 스트림은 작은 스트림(64 바이트 단위)에 담는다."""
    entries = [{"name": "Root Entry", "type": 5, "children": []}]
    storages = {}
    for path in streams:
        parts = path.split("/")
        parent = 0
        if len(parts) == 2:
            if parts[0] not in storages:
                entries.append({"name": parts[0], "type": 1, "children": []})
                storages[parts[0]] = len(entries) - 1
                entries[0]["children"].append(len(entries) - 1)
            parent = storages[parts[0]]
        elif len(parts) != 1:
            raise ValueError("한 단계 저장소까지만 짓는다")
        entries.append({"name": parts[-1], "type": 2, "children": [], "data": streams[path]})
        entries[parent]["children"].append(len(entries) - 1)

    mini, minifat, big = bytearray(), [], []
    for entry in entries:
        if entry["type"] != 2:
            continue
        data = entry["data"]
        if len(data) < 4096:
            entry["start"] = len(mini) // 64 if data else _END
            count = (len(data) + 63) // 64
            minifat += [len(minifat) + i + 1 for i in range(count - 1)] + ([_END] if count else [])
            mini += data.ljust(count * 64, b"\0")
        else:
            big.append(entry)

    sectors: list[bytes] = []
    fat: list[int] = []

    def chain(data: bytes) -> int:
        count = (len(data) + 511) // 512
        if not count:
            return _END
        first = len(sectors)
        for i in range(count):
            sectors.append(data[i * 512:(i + 1) * 512].ljust(512, b"\0"))
            fat.append(first + i + 1 if i < count - 1 else _END)
        return first

    for entry in big:
        entry["start"] = chain(entry["data"])
    mini_start = chain(bytes(mini))
    minifat_bytes = struct.pack(f"<{len(minifat)}I", *minifat) if minifat else b""
    minifat_start = chain(minifat_bytes) if minifat_bytes else _END

    def key(i):
        name = entries[i]["name"]
        return len(name), name.upper()

    def tree(ids):
        """형제를 이름 차례의 이진 탐색 나무로 — 가운데가 뿌리."""
        if not ids:
            return _NONE
        ids = sorted(ids, key=key)
        middle = len(ids) // 2
        entries[ids[middle]]["left"] = tree(ids[:middle])
        entries[ids[middle]]["right"] = tree(ids[middle + 1:])
        return ids[middle]

    for entry in entries:
        entry["child"] = tree(entry["children"]) if entry["type"] in {1, 5} else _NONE
    directory = bytearray()
    for entry in entries:
        name = entry["name"].encode("utf-16-le") + b"\0\0"
        if entry["type"] == 5:
            start, size = mini_start, len(mini)
        elif entry["type"] == 2:
            start, size = entry["start"], len(entry["data"])
        else:
            start, size = 0, 0
        directory += (name.ljust(64, b"\0") + struct.pack("<HBB", len(name), entry["type"], 1)
                      + struct.pack("<III", entry.get("left", _NONE), entry.get("right", _NONE), entry["child"])
                      + bytes(16) + struct.pack("<I", 0) + bytes(16) + struct.pack("<II", start, size) + bytes(4))
    while len(directory) % 512:
        directory += (bytes(64) + struct.pack("<HBB", 0, 0, 0) + struct.pack("<III", _NONE, _NONE, _NONE)
                      + bytes(16 + 4 + 16) + struct.pack("<II", 0, 0) + bytes(4))
    directory_start = chain(bytes(directory))

    fat_count = 1
    while (len(sectors) + fat_count) > fat_count * 128:
        fat_count += 1
    if fat_count > 109:
        raise ValueError("문서가 너무 크다(이 생성기는 DIFAT 을 쓰지 않는다)")
    fat_ids = list(range(len(sectors), len(sectors) + fat_count))
    fat += [_FAT] * fat_count
    fat += [_FREE] * (fat_count * 128 - len(fat))
    fat_bytes = struct.pack(f"<{len(fat)}I", *fat)
    header = (b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1" + bytes(16)
              + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + bytes(6)
              + struct.pack("<IIIIIIIII", 0, fat_count, directory_start, 0, 4096, minifat_start,
                            (len(minifat_bytes) + 511) // 512, _END, 0)
              + struct.pack("<109I", *(fat_ids + [_FREE] * (109 - fat_count))))
    return header + b"".join(sectors) + fat_bytes


WRITERS = {"md": to_markdown, "pdf": to_pdf, "xlsx": to_xlsx, "docx": to_docx, "hwpx": to_hwpx, "hwp": to_hwp}


def render(fmt: str, title: str, blocks: list[Block]) -> bytes:
    return WRITERS[fmt](title, blocks)
