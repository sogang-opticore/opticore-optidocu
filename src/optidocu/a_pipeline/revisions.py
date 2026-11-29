"""Resolve explicit old/new drawing references from the current intake packet."""
import re
from collections import defaultdict
from decimal import Decimal

_REV = r"[A-Za-z0-9_-]+"
_HEADER = re.compile(rf"문서번호\s*:\s*([\w.-]+)\s*·\s*개정\s*:\s*({_REV})")
_MAPPING = re.compile(rf"(?:기존|이전)\s*도면의\s*\w+\s*비교표기는\s*({_REV}),\s*이번\s*요청\s*\w+은?\s*({_REV})와?\s*대응")
_PAIR = re.compile(rf"(?:선행|이전|기존)\s*요청\s*[^.,]*?의\s*({_REV})판과\s*이번\s*({_REV})판을\s*구분")
_NUM = r"[-+]?\d+(?:\.\d+)?"
_TABLE = re.compile(rf"특성:\s*([^·]+?)\s*·\s*(?:기존|이전)\s+({_REV})\s+x/y:\s*({_NUM})\s*/\s*({_NUM})\s*·\s*({_REV})\s+x/y:\s*({_NUM})\s*/\s*({_NUM})(?:\s*·|$)", re.I)


def drawing_headers(chunks):
    headers = {}
    for c in chunks:
        if c.get('is_drawing') and (match := _HEADER.search(c['text'])):
            headers[c.get('document_id') or c.get('filename')] = match.groups()
    return headers


def compatible_revision_notes(left, right, chunks, headers):
    for mapping, other in ((left, right), (right, left)):
        if mapping['kind'] != 'source_condition' or other['kind'] not in ('source_condition', 'drawing_identity'):
            continue
        mapping_cite = mapping['citations'][0]
        match = _MAPPING.search(mapping_cite['quote'])
        if not match or not _MAPPING.search(mapping['text']):
            continue
        old, new = match.groups()
        if old == new:
            continue
        source = chunks.get(mapping_cite['chunk_id'], {})
        transition = re.search(rf"([\w.-]+)/{re.escape(old)}\s*→\s*\1/{re.escape(new)}(?![A-Za-z0-9_-])", source.get('text',''))
        if not transition:
            continue
        for cite in other['citations']:
            pair = _PAIR.search(cite['quote'])
            if pair and pair.groups() == (old, new) and _PAIR.search(other['text']):
                return True
            chunk = chunks.get(cite['chunk_id'], {})
            if (other['kind'] == 'drawing_identity' and headers.get(chunk.get('document_id') or chunk.get('filename')) == (transition[1], old)
                    and re.search(rf'개정\s*{re.escape(old)}(?![A-Za-z0-9_-])', cite['quote'])):
                return True
    return False


def coordinate_comparisons(chunks, excerpts, question):
    headers = drawing_headers(chunks)
    linked = {c.get('document_id') or c.get('filename') for c in excerpts}
    rows = defaultdict(list)
    for c in chunks:
        doc = c.get('document_id') or c.get('filename')
        if doc not in linked or doc not in headers or c.get('kind') != 'table_row':
            continue
        m = _TABLE.match(c['text'])
        if not m:
            continue
        feature, old, ox, oy, new, nx, ny = m.groups()
        drawing, revision = headers[doc]
        if revision != new or not re.search(re.escape(drawing+'/'+new)+r'(?![A-Za-z0-9_-])', question, re.I):
            continue
        if not re.search(r'(?<![A-Za-z0-9])'+re.escape(feature)+r'(?![A-Za-z0-9])', question, re.I):
            continue
        rows[feature].append((c, old, new, (ox, oy), (nx, ny)))
    return {f: v[0] for f,v in rows.items() if len(v)==1}


def stale_coordinate(text, feature, old, before, after):
    if not re.search(r'(?<![A-Za-z0-9])'+re.escape(feature)+r'(?![A-Za-z0-9])', text, re.I):
        return False
    def historical_reference(position):
        prefix = re.split(r"[;\n]|(?<!\d)\.\s+", text[:position])[-1]
        roles = list(re.finditer(rf"기존|이전|종전|{re.escape(old)}판|이번|현재|현행|(?:변경|이동)\s*후", prefix))
        return bool(roles and re.fullmatch(rf"기존|이전|종전|{re.escape(old)}판", roles[-1][0]))

    # A coordinate pair may be written without separate axis labels in review questions.
    for pair in re.finditer(rf"(?:좌표|x\s*/\s*y)\s*[:=(]?\s*({_NUM})\s*[/,]\s*({_NUM})(?!\d|\.\d)", text, re.I):
        values = tuple(map(Decimal, pair.groups()))
        if values == tuple(map(Decimal, before)) and values != tuple(map(Decimal, after)) and not historical_reference(pair.start()):
            return True
    for axis, previous, current in zip('xy', before, after):
        if Decimal(previous) == Decimal(current):
            continue
        for hit in re.finditer(rf'(?<![A-Za-z]){axis}(?:좌표)?\s*[:=]?\s*({_NUM})(?!\d|\.\d)', text, re.I):
            if Decimal(hit[1]) == Decimal(previous) and not historical_reference(hit.start()):
                return True
    return False
