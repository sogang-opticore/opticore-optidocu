"""PDF · Excel · Word 시험 파일을 시험 시점에 짓는다 — 원본 형식 파일은 저장소에 두지 않는다(.gitignore · 자료 관리 기준)."""

import io

import pytest


@pytest.fixture
def make_pdf():
    """blocks → PDF 바이트. ("p", 글) 문단 · ("table", 행 목록) 선을 그은 표 · ("page",) 쪽 넘김."""
    pytest.importorskip("pdfplumber")
    pytest.importorskip("reportlab")
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    pdfmetrics.registerFont(UnicodeCIDFont("HYGothic-Medium"))
    style = ParagraphStyle("ko", fontName="HYGothic-Medium", fontSize=10, leading=14)

    def build(*blocks) -> bytes:
        story = []
        for block in blocks:
            if block[0] == "p":
                story.append(Paragraph(block[1], style))
            elif block[0] == "gap":
                story.append(Spacer(1, 24))
            elif block[0] == "table":
                table = Table(block[1])
                table.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "HYGothic-Medium"),
                                           ("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
                story.append(table)
            elif block[0] == "page":
                story.append(PageBreak())
        buffer = io.BytesIO()
        SimpleDocTemplate(buffer, pagesize=A4, title="test", author="test", creator="test", producer="test",
                          invariant=1).build(story)
        return buffer.getvalue()

    return build


@pytest.fixture
def scanned_pdf():
    """글 층이 없는 한 쪽짜리 PDF(사각형만 그린 쪽) — 스캔 문서 흉내."""
    pytest.importorskip("reportlab")
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    page = canvas.Canvas(buffer, invariant=1)
    page.rect(100, 100, 200, 300, fill=1)
    page.showPage()
    page.save()
    return buffer.getvalue()


@pytest.fixture
def make_xlsx():
    """openpyxl 통합 문서를 고치는 함수 → .xlsx 바이트. 첫 시트 이름은 「Sheet」다."""
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook

    def build(edit) -> bytes:
        book = Workbook()
        edit(book)
        buffer = io.BytesIO()
        book.save(buffer)
        return buffer.getvalue()

    return build


WORD_NAMESPACES = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                   'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
                   'xmlns:v="urn:schemas-microsoft-com:vml"')


@pytest.fixture
def make_docx():
    """본문 XML(<w:body> 안쪽) → .docx 바이트. styles · numbering(각 부분의 안쪽 XML)과 그 밖의 부분(머리글 등)은 선택."""
    import zipfile

    def build(body: str, styles: str = "", numbering: str = "", parts: dict[str, str] | None = None) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?>'
                             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
            archive.writestr("word/document.xml", f'<?xml version="1.0" encoding="UTF-8"?>'
                             f'<w:document {WORD_NAMESPACES}><w:body>{body}</w:body></w:document>')
            if styles:
                archive.writestr("word/styles.xml", f"<w:styles {WORD_NAMESPACES}>{styles}</w:styles>")
            if numbering:
                archive.writestr("word/numbering.xml", f"<w:numbering {WORD_NAMESPACES}>{numbering}</w:numbering>")
            for name, xml in (parts or {}).items():
                archive.writestr(name, xml)
        return buffer.getvalue()

    return build
