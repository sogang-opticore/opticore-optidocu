"""Extract line-backed observations from registered H-case Markdown before chunking."""
from __future__ import annotations

import re
from pathlib import PurePosixPath

from optidocu.ingestion.header import parse_header
from optidocu.ingestion.tables import cells, is_separator

# Identifier boundaries are ASCII so a Korean postposition does not hide a part number.
PART = re.compile(r"(?<![a-z0-9-])([a-z][a-z0-9]*-[a-z]{1,8}\d{2,6})(?![a-z0-9-])", re.I)
_REQUEST = re.compile(r"\bREQ-([A-Z0-9]+)-\d{4}-\d+", re.I)
TOPICS = {
    "검사·품질": r"검사|품질|시편|로트추적|측정",
    "납기·물류": r"납기|도착|운송|물류|포장",
    "소재·조달": r"소재|조달|원자재|공급자|공급사",
    "공정·금형": r"공정|금형|치구|지그",
    "가격·원가": r"가격|단가|원가|견적",
}


def is_history_source(source: str, case: str) -> bool:
    parts = PurePosixPath(source).parts
    if parts[:2] == ("datasets", "automotive-rfq"):
        parts = parts[2:]
    return (bool(re.fullmatch(r"H\d+", case)) and len(parts) == 3
            and parts[:2] == ("histories", case) and parts[2].endswith(".md"))


def project_history(content: bytes, source: str, case: str) -> dict | None:
    if not is_history_source(source, case):
        return None
    lines = content.decode("utf-8-sig").splitlines()
    header = parse_header(lines)
    request = _REQUEST.search(header.fields.get("요청번호", ""))
    if not request:
        return None
    customer = request.group(1).upper()
    title = header.title
    issuer_field = ""
    if "접수" in title and re.search("배정|담당", title):
        event = "intake"
    else:
        issuer_field = next((k for k, v in header.fields.items()
                             if k in {"작성자·역할", "작성·확인 역할", "작성자/발신", "발신/작성", "작성/발신"}
                             and re.match(re.escape(customer) + r"-PUR\b", v)), "")
        if not issuer_field or not re.search("주문|발주", title):
            return None
        event = "order"

    cited = {1: lines[0]}
    parts = {}
    topics = {}
    customer_line = date_line = issuer_line = None
    issued = header.fields.get("작성·발행", "")[:10]
    columns = []
    for number, line in enumerate(lines, 1):
        if number <= header.end_line:
            if "요청번호" in line and request.group() in line:
                customer_line = number
            if issuer_field and issuer_field in line and customer + "-PUR" in line:
                issuer_line = number
            if "작성·발행" in line and issued and issued in line:
                date_line = number
            if any(key in line for key in ("요청행", "대상", "품번")):
                for part in PART.findall(line):
                    parts.setdefault(part.upper(), number)
        elif line.startswith("|"):
            row = cells(line)
            if number < len(lines) and is_separator(lines[number]):
                columns = row
            elif row and not is_separator(line):
                # Both key/value body tables and tables with a dedicated part-number column occur.
                values = row[1:] if "품번" in row[0] else [
                    value for key, value in zip(columns, row) if "품번" in key]
                for value in values:
                    for part in PART.findall(value):
                        parts.setdefault(part.upper(), number)
                if event == "intake" and re.search(r"(?:A-)?(?:QA|ENG|BUY|PLAN|SALES)|담당|검토", line):
                    for name, pattern in TOPICS.items():
                        if re.search(pattern, line):
                            topics.setdefault(name, number)
        else:
            columns = []

    if not customer_line:
        return None
    for number in [customer_line, date_line, issuer_line, *parts.values(), *topics.values()]:
        if number:
            cited[number] = lines[number - 1]
    return {"event": event, "customer": customer, "customer_line": customer_line,
            "date": issued if date_line else "", "date_line": date_line, "issuer_line": issuer_line, "parts": parts,
            "topics": topics, "lines": {str(i): line for i, line in sorted(cited.items())}}
