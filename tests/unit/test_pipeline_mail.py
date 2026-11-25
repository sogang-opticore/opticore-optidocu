from email.message import EmailMessage

from optidocu.backend.formats import check
from optidocu.ingestion.mail import attachments, render_mail
from optidocu.a_pipeline.sources import _svg_text


def test_mail_preserves_original_attachment_and_subject_without_remote_html():
    mail = EmailMessage()
    mail["Subject"] = "검사 요청"
    mail.set_content("<p>시편 3개 검사 요청</p><script>hidden()</script>", subtype="html")
    mail.add_attachment(b"# Drawing", maintype="text", subtype="markdown", filename="drawing.md")
    data = mail.as_bytes()
    assert check("a.eml", data).name == "email"
    assert list(attachments(data)) == [("drawing.md", b"# Drawing")]
    text = "\n".join(render_mail(data).lines)
    assert "검사 요청" in text and "시편 3개" in text and "hidden" not in text


def test_svg_text_only_and_dtd_ignored():
    assert _svg_text(b"<svg><path d='abc'/><text>Rev.<tspan>B</tspan></text></svg>") == [(3, "Rev.B")]
    assert not _svg_text(b"<!DOCTYPE svg><svg><text>B</text></svg>")
