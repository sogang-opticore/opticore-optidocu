"""Decode an RFC 5322 RFQ without fetching remote content."""
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser

from optidocu.ingestion.convert import Origin, Rendered


class _HTMLBody(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in {"br", "p", "div", "tr", "li"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        elif tag in {"p", "div", "tr", "li"}:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def message(data):
    return BytesParser(policy=policy.default).parsebytes(data)


def attachments(data):
    """Files carried by the mail: named attachments, and forwarded messages as `forwarded-<n>.eml`.

    A forwarded message (message/rfc822) has no file name, but it often holds the original request,
    so it is kept instead of being dropped. Unnamed inline parts (e.g. signature images) are skipped.
    """
    forwarded = 0
    for item in message(data).iter_attachments():
        if item.get_content_type() == "message/rfc822":
            forwarded += 1
            yield item.get_filename() or f"forwarded-{forwarded}.eml", item.get_content().as_bytes()
        elif item.get_filename():
            yield item.get_filename(), item.get_payload(decode=True) or b""


def render_mail(data):
    mail = message(data)
    part = mail.get_body(preferencelist=("plain", "html"))
    body = part.get_content() if part is not None else ""
    if part is not None and part.get_content_subtype() == "html":
        parser = _HTMLBody()
        parser.feed(body)
        body = "".join(parser.parts)
    result = Rendered()
    lines = [str(mail.get("Subject") or ""), "", *body.splitlines()]
    for index, line in enumerate(lines, 1):
        result.add(line, Origin("lines", lines=f"L{index}"))
    return result
