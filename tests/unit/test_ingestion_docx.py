"""Word(.docx) → Markdown 변환본(1.1.3) — 줄마다 원본 위치(문단 · 표 행)가 붙고, 기존 분할기가 읽는 꼴인가."""

import io
import zipfile
from xml.sax.saxutils import escape

import pytest

from optidocu.ingestion import convert
from optidocu.ingestion.convert import DocxLimitError, Origin, _number, render_docx
from optidocu.ingestion.splitter import split_body
from optidocu.ingestion.upload import UploadFile, load_upload


def run(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def p(text: str = "", style: str | None = None, num: int | None = None, ilvl: int | None = None,
      outline: int | None = None) -> str:
    props = f'<w:pStyle w:val="{style}"/>' if style else ""
    if num is not None:
        level = f'<w:ilvl w:val="{ilvl}"/>' if ilvl is not None else ""
        props += f'<w:numPr>{level}<w:numId w:val="{num}"/></w:numPr>'
    if outline is not None:
        props += f'<w:outlineLvl w:val="{outline}"/>'
    return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{run(text) if text else ''}</w:p>"


def cell(text: str, span: int | None = None, merge: str | None = None) -> str:
    props = f'<w:gridSpan w:val="{span}"/>' if span else ""
    props += {"restart": '<w:vMerge w:val="restart"/>', "continue": "<w:vMerge/>"}.get(merge or "", "")
    return f"<w:tc>{f'<w:tcPr>{props}</w:tcPr>' if props else ''}{p(text)}</w:tc>"   # a Word cell always holds a paragraph


def table(*rows) -> str:
    return "<w:tbl>" + "".join(
        "<w:tr>" + "".join(c if c.startswith("<w:tc>") else cell(c) for c in row) + "</w:tr>" for row in rows) + "</w:tbl>"


STYLES = (
    '<w:style w:type="paragraph" w:styleId="1"><w:name w:val="heading 1"/></w:style>'      # Korean Word: ID 「1」
    '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="a3"><w:name w:val="Title"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="Clause"><w:name w:val="조항"/><w:basedOn w:val="1"/></w:style>'
    '<w:style w:type="character" w:styleId="Heading2Char"><w:name w:val="heading 2 Char"/></w:style>'
)
NUMBERING = (
    '<w:abstractNum w:abstractNumId="0">'
    '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl>'
    '<w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1.%2."/></w:lvl>'
    '</w:abstractNum>'
    '<w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/></w:lvl>'
    '</w:abstractNum>'
    '<w:abstractNum w:abstractNumId="2"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="ganada"/>'
    '<w:lvlText w:val="%1."/></w:lvl></w:abstractNum>'
    '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
    '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
    '<w:num w:numId="3"><w:abstractNumId w:val="2"/></w:num>'
    '<w:num w:numId="4"><w:abstractNumId w:val="0"/>'
    '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>'
)
REQUIREMENTS = [["요구번호", "분야", "요구"], ["R01", "형상", "DWG-B-MP120/A 유지"], ["R02", "포장", "50개/상자 | VCI"]]


def located(rendered, needle):
    index = next(i for i, line in enumerate(rendered.lines) if needle in line)
    return rendered.lines[index], rendered.origins[index]


def test_word_paragraphs_tables_and_lists_keep_their_paragraph_and_row(make_docx):
    body = "".join([
        p("고객 B 견적요청서", style="a3"), p(""), p("요구 사항", style="1"), p("견적 유효기간을 명시하십시오."),
        table(*REQUIREMENTS),
        p("납기 회신", num=1, ilvl=0), p("최초 납품일", num=1, ilvl=1), p("포장 사양", num=1, ilvl=0),
        p("VCI 포장", num=2),
        p("# 해시로 시작하는 문단"),
        "<w:p><w:r><w:t>수량</w:t><w:tab/><w:t>2,000개</w:t><w:br/><w:t>월 500개</w:t></w:r></w:p>",
        "<w:p>" + run("납기 ") + "<w:del><w:r><w:t>11월</w:t></w:r></w:del><w:ins>" + run("12월") + "</w:ins>"
        + run(" 말") + "</w:p>",
    ])
    rendered = render_docx(make_docx(body, STYLES, NUMBERING))
    assert len(rendered.lines) == len(rendered.origins)
    assert located(rendered, "고객 B 견적요청서") == ("# 고객 B 견적요청서", Origin("paragraph", paragraph=1))
    assert located(rendered, "요구 사항") == ("# 요구 사항", Origin("paragraph", paragraph=2))   # the empty paragraph is not counted
    assert located(rendered, "견적 유효기간")[1] == Origin("paragraph", paragraph=3)
    assert "| 요구번호 | 분야 | 요구 |" in rendered.lines
    assert located(rendered, "| R02 |") == ("| R02 | 포장 | 50개/상자 \\| VCI |", Origin("table", table=1, row=3))
    # Word draws list numbers at display time; they are replayed so clause numbers stay in the text.
    assert [line for line in rendered.lines if line.startswith("- ")] == [
        "- 1. 납기 회신", "- 1.1. 최초 납품일", "- 2. 포장 사양", "- VCI 포장"]
    assert located(rendered, "포장 사양")[1] == Origin("paragraph", paragraph=6)
    assert "\\# 해시로 시작하는 문단" in rendered.lines
    assert "수량 2,000개 월 500개" in rendered.lines
    assert "납기 12월 말" in rendered.lines and "11월" not in "\n".join(rendered.lines)
    assert rendered.units == [] and rendered.notes == []

    pieces = {piece.text: piece for piece in split_body(rendered.lines, 0, "intake/rfq.docx")[0]}
    assert pieces["견적 유효기간을 명시하십시오."].kind == "paragraph"
    assert pieces["견적 유효기간을 명시하십시오."].section[-1] == "요구 사항"
    assert pieces["요구번호: R02 · 분야: 포장 · 요구: 50개/상자 | VCI"].kind == "table_row"
    assert "1.1. 최초 납품일" in pieces and "VCI 포장" in pieces


def test_merged_cells_are_filled_and_a_one_row_table_is_a_line(make_docx):
    body = table([cell("항목", span=2), "값"],
                 [cell("포장", merge="restart"), "수량", "50개/상자"],
                 [cell("", merge="continue"), "방식", "VCI"]) + table(["단일 행 표", "", "비고"])
    rendered = render_docx(make_docx(body))
    assert "| 항목 | 항목 | 값 |" in rendered.lines
    assert located(rendered, "방식") == ("| 포장 | 방식 | VCI |", Origin("table", table=1, row=3))
    assert located(rendered, "단일 행 표") == ("단일 행 표 비고", Origin("table", table=2, row=1))


def test_only_the_body_is_read_and_pictures_are_reported(make_docx):
    body = ("<w:sdt><w:sdtContent>" + p("콘텐츠 컨트롤 안의 요청") + "</w:sdtContent></w:sdt>"
            + "<w:p><w:r><w:drawing><pic:pic/></w:drawing></w:r></w:p>" + p("그림 다음 문단"))
    outside = '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">' + p("머리글 회사명") + "</w:hdr>"
    rendered = render_docx(make_docx(body, parts={"word/header1.xml": outside, "word/footnotes.xml": outside}))
    text = "\n".join(rendered.lines)
    assert "콘텐츠 컨트롤 안의 요청" in text and "머리글" not in text
    assert located(rendered, "그림 다음 문단")[1] == Origin("paragraph", paragraph=2)   # the picture-only paragraph has no text
    assert rendered.notes == [("image_not_read", None, "그림 1개는 읽지 않았다(글만 변환)")]


def test_heading_styles_and_list_numbers_follow_word(make_docx):
    styles = STYLES + (
        '<w:style w:type="paragraph" w:styleId="H1N"><w:name w:val="heading 1"/>'
        '<w:pPr><w:numPr><w:numId w:val="5"/></w:numPr></w:pPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="H2N"><w:name w:val="heading 2"/>'
        '<w:pPr><w:numPr><w:numId w:val="5"/></w:numPr></w:pPr></w:style>')
    numbering = NUMBERING + (
        '<w:abstractNum w:abstractNumId="3">'
        '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:pStyle w:val="H1N"/>'
        '<w:lvlText w:val="제%1조"/></w:lvl>'
        '<w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:pStyle w:val="H2N"/>'
        '<w:lvlText w:val="%1.%2"/></w:lvl></w:abstractNum>'
        '<w:num w:numId="5"><w:abstractNumId w:val="3"/></w:num>')
    body = "".join([
        p("목적", style="H1N"), p("적용 범위", style="H2N"), p("정의", style="H1N"),
        p("첫째", num=1), p("둘째", num=1), p("다시 처음", num=4), p("그다음", num=4),
        p("가 항목", num=3), p("번호를 끈 문단", num=0),
        p("상속된 제목", style="Clause"), p("개요 수준 2", outline=1), p("본문 수준", style="1", outline=9),
    ])
    lines = render_docx(make_docx(body, styles, numbering)).lines
    assert "# 제1조 목적" in lines and "## 1.1 적용 범위" in lines and "# 제2조 정의" in lines
    assert [line for line in lines if line.startswith("- ")] == [
        "- 1. 첫째", "- 2. 둘째", "- 1. 다시 처음", "- 2. 그다음", "- 가. 가 항목"]
    assert "번호를 끈 문단" in lines
    assert "# 상속된 제목" in lines and "## 개요 수준 2" in lines and "본문 수준" in lines


@pytest.mark.parametrize("value, fmt, expected", [
    (4, "upperRoman", "IV"), (9, "lowerRoman", "ix"), (28, "lowerLetter", "bb"), (2, "upperLetter", "B"),
    (3, "decimalEnclosedCircle", "③"), (5, "chosung", "ㅁ"), (15, "ganada", "가"), (7, "decimalZero", "07"),
    (12, "koreanCounting", "12"),
])
def test_list_number_formats(value, fmt, expected):
    assert _number(value, fmt) == expected


def test_same_bytes_give_the_same_rendering(make_docx):
    data = make_docx(p("요구 사항", style="1") + table(*REQUIREMENTS), STYLES)
    first, second = render_docx(data), render_docx(data)
    assert (first.lines, first.origins) == (second.lines, second.origins)


def with_doctype(docx: bytes) -> bytes:
    """The same Word file whose document.xml declares a DTD with an entity."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(docx)) as source, zipfile.ZipFile(buffer, "w") as target:
        for item in source.infolist():
            data = source.read(item)
            if item.filename == "word/document.xml":
                data = b'<?xml version="1.0"?><!DOCTYPE w:document [<!ENTITY x "boom">]>' + data.split(b"?>", 1)[1]
            target.writestr(item, data)
    return buffer.getvalue()


def test_unreadable_and_oversized_word_files_fail_alone(make_docx, monkeypatch):
    def load(content):
        return load_upload(UploadFile("doc-1", "요청서.docx", "docx", content))

    good = load(make_docx(p("요구 사항", style="1") + p("견적을 회신해 주십시오."), STYLES))
    assert good.status == "processed"
    assert [o for item in good.located for o in item.origins] == [Origin("paragraph", paragraph=2)]

    entity = with_doctype(make_docx(p("x")))
    with pytest.raises(ValueError):
        render_docx(entity)
    assert (load(entity).status, load(entity).reason) == ("failed", "unreadable")

    monkeypatch.setattr(convert, "MAX_DOCX_PART_BYTES", 10)
    with pytest.raises(DocxLimitError):
        render_docx(make_docx(p("긴 문서")))
    limited = load(make_docx(p("긴 문서")))
    assert (limited.status, limited.reason) == ("failed", "docx_limit_exceeded")
