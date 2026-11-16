"""패킷 전부(72)의 조각을 원문과 전수 대조한다 — 분할기를 쓰지 않고 이 파일의 규칙으로 원문 줄에서 다시 지어 견준다.

- 조각마다: 원문 위치의 줄에서 다시 지은 글 · 머리행 · 제목 경로 · 참조가 조각과 같다(표 안 품번 · 문서번호도 글자 그대로).
- 문서마다: 본문의 내용 줄(빈 줄 · 제목 · 표 머리행 · 구분 행 · 칸이 모두 빈 행을 뺀 줄)이 조각 하나에 꼭 한 번 들어간다.
  본문이 어디서 시작하는지(머리말 끝)도 머리말 파서를 쓰지 않고 이 파일의 규칙으로 따로 잰다(팀원 리뷰 2026-11-16 1.1.2 ①).
- 패킷마다: 입력 제외 경로의 문서 0 · 실패 0 · 효력은 패킷 값 그대로 · SVG 는 건너뜀.
"""

import json
import posixpath
import re
from collections import Counter, defaultdict
from itertools import zip_longest
from pathlib import Path

import pytest

from optidocu.ingestion.build import build_chunk_set
from optidocu.ingestion.packet import list_packets

ROOT = Path(__file__).resolve().parents[2]
LINK = re.compile(r"!?\[([^\]]*)\]\(([^)\s]*)\)")
MARK = re.compile(r"^(?:[-*+]|\d{1,3}[.)])\s+")
HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
EXCLUDED = ("datasets/automotive-rfq/authoring/", "datasets/automotive-rfq/evaluation/", "datasets/automotive-rfq/manifests/")


def label(s):
    return LINK.sub(lambda m: m.group(1), s)


def targets(doc_path, lines):
    out = []
    for line in lines:
        for m in LINK.finditer(line):
            t = m.group(2)
            r = t if "://" in t else posixpath.normpath(posixpath.join(posixpath.dirname(doc_path), t))
            if r not in out:
                out.append(r)
    return out


def cells(row):
    """GFM 칸 가름 — escape 되지 않은 `|` 로만 나눈다(`\\|` 는 글자 `|`)."""
    b = row.strip()
    b = b[1:] if b.startswith("|") else b
    b = b[:-1] if b.endswith("|") and not b.endswith("\\|") else b
    out, cur, k = [], "", 0
    while k < len(b):
        if b[k] == "\\" and b[k + 1:k + 2] == "|":
            cur, k = cur + "|", k + 2
        elif b[k] == "|":
            out, cur, k = out + [cur.strip()], "", k + 1
        else:
            cur, k = cur + b[k], k + 1
    return out + [cur.strip()]


def sections(lines):
    """줄 번호 → 그 줄 위 제목 경로(첫 줄의 문서 제목은 빼고)."""
    stack, at = [], {}
    for i, line in enumerate(lines, 1):
        m = HEAD.match(line.rstrip())
        if m and i > 1:
            level = len(m.group(1))
            stack = [s for s in stack if s[0] < level] + [(level, label(m.group(2)))]
        at[i] = [t for _, t in stack]
    return at


def table_top(lines, n):
    top = n
    while top > 1 and lines[top - 2].startswith("|"):
        top -= 1
    return top


def rebuild(chunk, lines, doc_path):
    s, e = chunk.locator.start, chunk.locator.end
    span = [ln.rstrip() for ln in lines[s - 1:e]]
    if chunk.kind == "paragraph":
        return label("\n".join(span)), None
    if chunk.kind == "list_item":
        assert MARK.match(span[0]) and all(lines[k - 1][:1].isspace() for k in range(s + 1, e + 1))
        return label("\n".join([MARK.sub("", span[0], count=1)] + [ln.strip() for ln in span[1:]])), None
    assert s == e and span[0].startswith("|")
    top = table_top(lines, s)
    assert s >= top + 2, "표 머리행 · 구분 행은 조각이 아니다"
    head = [label(c) for c in cells(lines[top - 1])]
    pieces = []
    for h, v in zip_longest(head, [label(c) for c in cells(span[0])], fillvalue=""):
        pieces.append(f"{h}: {v}" if h and v else f"{h}:" if h else v)
    return " · ".join(p for p in pieces if p), head


PAIR = re.compile(r"^[^:|\[\]]{1,12}?:")


def header_end(lines):
    """머리말 마지막 줄(1부터) — 제목 다음의 `이름: 값` 줄들, 그 뒤(빈 줄을 건너)의 「항목 | 내용」 표는 첫 칸이
    `문서번호` 로 시작하는 행이 있을 때만 머리말이다. 어디에도 문서번호가 없으면 머리말 없음(제목 줄까지)."""
    n, i = len(lines), 1 if lines and lines[0].startswith("# ") else 0
    start = i
    while i < n and not lines[i].strip():
        i += 1
    j = i
    while j < n and lines[j].strip() and not lines[j].startswith(("|", "#")) and PAIR.match(lines[j].split(" · ")[0].strip()):
        j += 1
    t = j
    while t < n and not lines[t].strip():
        t += 1
    u = t
    if t < n and lines[t].startswith("|") and cells(lines[t]) == ["항목", "내용"]:
        while u < n and lines[u].startswith("|"):
            u += 1
    line_id = any(p.strip().startswith("문서번호") for ln in lines[i:j] for p in ln.split(" · "))
    table_id = any(cells(r)[0].startswith("문서번호") for r in lines[t + 2:u])
    if table_id:
        return u
    return j if line_id else start


def content_lines(lines, header_end):
    want = set()
    for i, line in enumerate(lines, 1):
        if i <= header_end or not line.strip() or HEAD.match(line.rstrip()):
            continue
        if line.startswith("|"):
            top = table_top(lines, i)
            block_ok = len(lines) > top and re.match(r"^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?$", lines[top].strip())
            if block_ok and (i - top < 2 or not any(cells(line))):
                continue
        want.add(i)
    return want


@pytest.fixture(scope="module")
def chunk_sets():
    return [build_chunk_set(ROOT, case, stage) for case, stage in list_packets(ROOT)]


def test_all_72_packets_without_failures_or_excluded_inputs(chunk_sets):
    assert len(chunk_sets) == 72
    for cs, st in chunk_sets:
        assert cs.failures == [] and st.opened_excluded == 0, cs.packet_id
        # 공유판에는 모호한 머리말 표 · 칸 수가 다른 행 · 상한(800자)을 넘는 조각이 없다(팀원 리뷰 반영 뒤 실측)
        assert cs.diagnostics == [] and st.longest <= 800, (cs.packet_id, cs.diagnostics[:2])
        assert not any(d.path.startswith(EXCLUDED) for d in cs.documents)
        packet = json.loads((ROOT / f"datasets/automotive-rfq/manifests/packets/{cs.packet_id.split('-', 1)[0]}/{cs.stage}.json")
                            .read_text(encoding="utf-8"))
        want = {(d["world_id"], d["doc_id"], d["doc_revision"]): (d["effective_from"], d["effective_until"]) for d in packet["documents"]}
        got = {(m.doc.world_id, m.doc.doc_id, m.doc.doc_revision):
               (m.effective_from and m.effective_from.isoformat(), m.effective_until and m.effective_until.isoformat()) for m in cs.documents}
        assert got == want, cs.packet_id
        assert {s.doc.key for s in cs.skipped} == {m.doc.key for m in cs.documents if m.media == "svg"}
        assert all(s.reason == "svg_drawing" for s in cs.skipped)


def test_every_chunk_matches_its_source_lines_and_covers_the_body(chunk_sets):
    seen: dict[str, object] = {}
    by_doc: dict[str, list] = defaultdict(list)
    metas = {}
    for cs, _ in chunk_sets:
        meta = {m.doc.key: m for m in cs.documents}
        metas.update({k: m for k, m in meta.items() if m.media == "markdown"})
        for c in cs.chunks:
            dumped = c.model_dump(mode="json")
            if c.chunk_id in seen:
                assert seen[c.chunk_id] == dumped, f"같은 조각 ID 인데 패킷마다 다르다: {c.chunk_id}"
                continue
            seen[c.chunk_id] = dumped
            by_doc[c.doc.key].append(c)
            assert c.target == meta[c.doc.key].target
    checked = Counter()
    for key, m in metas.items():
        chunks = by_doc.get(key, [])
        lines = (ROOT / m.path).read_text(encoding="utf-8").split("\n")
        lines = lines[:-1] if lines and lines[-1] == "" else lines
        heads = sections(lines)
        covered = Counter()
        for c in chunks:
            assert 1 <= c.locator.start <= c.locator.end <= len(lines), c.chunk_id
            text, head = rebuild(c, lines, m.path)
            assert c.text == text, c.chunk_id
            assert c.table_header == head, c.chunk_id
            assert c.section == heads[c.locator.start], c.chunk_id
            assert c.refs == targets(m.path, lines[c.locator.start - 1:c.locator.end]), c.chunk_id
            covered.update(range(c.locator.start, c.locator.end + 1))
            checked[c.kind] += 1
        assert all(v == 1 for v in covered.values()), f"줄이 두 조각에 들어갔다: {key}"
        assert m.header_end_line == header_end(lines), f"머리말 끝이 이 파일의 규칙과 다르다: {key}"
        assert set(covered) == content_lines(lines, header_end(lines)), f"조각에 안 들어간 내용 줄이 있다: {key}"
    # 6,196 → 6,221: 줄 꼴 머리말 뒤의 본문 「항목 | 내용」 표 넷(H21-Q 9행 · H07-BUY 4 · H07-PO 7 · H07-REQ 5)이
    # 머리말로 흡수되던 것을 본문 표 행 조각 25개로 되살렸다(팀원 리뷰 2026-11-16 1.1.2 ①)
    assert sum(checked.values()) == len(seen) == 6221
    assert len(metas) == 987 and set(by_doc) <= set(metas)


def test_h21_price_row_is_a_chunk(chunk_sets):
    """리뷰 회귀 사례 — D01 취합 패킷의 H21-Q L17(`310원/개`)이 조각이다(그 전에는 머리말에만 남아 검색에서 빠졌다)."""
    cs = next(cs for cs, _ in chunk_sets if cs.packet_id == "D01-collection")
    got = {c.chunk_id: c for c in cs.chunks}
    row = got["HIST-A-2025/QTE-REQ-B-2025-0021/01#L17"]
    assert row.kind == "table_row" and row.table_header == ["항목", "내용"]
    assert row.text.startswith("항목: 단가/로트금액 · 내용: 310원/개,2,000개당620,000원")
    assert [f"L{n}" for n in range(15, 24)] == [k.rsplit("#", 1)[1] for k in got if k.startswith("HIST-A-2025/QTE-REQ-B-2025-0021/01#")][:9]
    meta = next(m for m in cs.documents if m.doc.doc_id == "QTE-REQ-B-2025-0021")
    assert meta.header_end_line == 11 and "단가/로트금액" not in meta.header
    assert cs.diagnostics == []
