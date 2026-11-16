"""패킷 하나 → 조각 묶음(ChunkSet) — 읽기 · 머리말 · 분할 · 공통 구조를 잇는다(1.1.2 A6).

같은 입력이면 같은 바이트가 나온다 — 시각 · 무작위 · 환경에 따라 바뀌는 값을 결과에 넣지 않는다.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from optidocu.contracts.documents import ChunkSet, DocumentMeta, LineSpan
from optidocu.ingestion import to_contract
from optidocu.ingestion.header import parse_header
from optidocu.ingestion.packet import excluded_reason, load_documents, read_packet
from optidocu.ingestion.splitter import MAX_CHARS, split_body

SVG_SKIP = ("svg_drawing", "이번 판은 도면(SVG)에서 조각을 만들지 않는다 — 문서 정보와 지문만 남긴다")


@dataclass
class PacketStats:
    """한 패킷을 처리하며 센 것 — 보고 · 요약용(조각 묶음에는 넣지 않는다)."""

    documents: int = 0
    markdown: int = 0
    opened: int = 0
    opened_excluded: int = 0
    header_forms: Counter = field(default_factory=Counter)
    header_key_mismatch: int = 0
    kinds: Counter = field(default_factory=Counter)
    skipped: Counter = field(default_factory=Counter)
    failures: Counter = field(default_factory=Counter)
    empty_rows: int = 0
    split_paragraphs: int = 0
    oversize_lines: int = 0
    oversize_rows: int = 0
    oversize_items: int = 0
    unseparated_tables: int = 0
    longest: int = 0
    diagnostics: Counter = field(default_factory=Counter)

    @property
    def chunks(self) -> int:
        return sum(self.kinds.values())


def doc_lines(text: str) -> list[str]:
    """글을 줄 목록으로 — 마지막 줄바꿈 뒤의 빈 줄은 줄로 세지 않는다(편집기 줄 번호와 같게)."""
    lines = text.split("\n")
    return lines[:-1] if lines and lines[-1] == "" else lines


def build_chunk_set(root: Path, case: str, stage: str, max_chars: int = MAX_CHARS) -> tuple[ChunkSet, PacketStats]:
    root = Path(root)
    packet = read_packet(root, case, stage)
    loaded, problems, opened = load_documents(root, packet)
    stats = PacketStats(documents=len(packet.entries), opened=len(opened),
                        opened_excluded=sum(1 for path in opened if excluded_reason(path)))
    metas: list[DocumentMeta] = []
    chunks = []
    skipped = []
    notes = []
    for doc in loaded:
        if doc.media != "markdown":
            metas.append(to_contract.document_meta(doc, None))
            skipped.append(to_contract.skipped(doc, *SVG_SKIP))
            stats.skipped[SVG_SKIP[0]] += 1
            continue
        stats.markdown += 1
        lines = doc_lines(doc.text)
        header = parse_header(lines)
        stats.header_forms[header.form] += 1
        if (header.fields.get("문서번호"), header.fields.get("개정")) != (doc.entry.doc_id, doc.entry.doc_revision):
            stats.header_key_mismatch += 1
        meta = to_contract.document_meta(doc, header)
        metas.append(meta)
        notes.extend(to_contract.diagnostic(meta, *n) for n in header.notes)
        pieces, split = split_body(lines, header.end_line, doc.entry.path, max_chars)
        chunks.extend(to_contract.chunk(meta, p) for p in pieces)
        notes.extend(to_contract.diagnostic(meta, *n) for n in split.notes)
        for kind, n in split.kinds.items():
            stats.kinds[kind] += n
        stats.empty_rows += split.empty_rows
        stats.split_paragraphs += split.split_paragraphs
        stats.oversize_lines += split.oversize_lines
        stats.oversize_rows += split.oversize_rows
        stats.oversize_items += split.oversize_items
        stats.unseparated_tables += split.unseparated_tables
        stats.longest = max(stats.longest, split.longest)
    for p in problems:
        stats.failures[p.reason] += 1
    for n in notes:
        stats.diagnostics[n.code] += 1
    failures = [to_contract.failure(p) for p in problems]
    return to_contract.chunk_set(packet, metas, chunks, skipped, failures, notes, max_chars), stats


def serialize(chunk_set: ChunkSet) -> bytes:
    """조각 묶음 → JSON 바이트(UTF-8 · 칸 차례는 공통 구조의 정의 차례 · 끝에 줄바꿈 하나)."""
    return (json.dumps(chunk_set.model_dump(mode="json"), ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def source_lines(root: Path, meta: DocumentMeta, locator: LineSpan) -> list[str]:
    """조각의 원문 위치 → 원문 줄 — 검색 결과에서 원문으로 되돌아가는 길."""
    lines = doc_lines((Path(root) / meta.path).read_text(encoding="utf-8"))
    if locator.end > len(lines):
        raise ValueError(f"원문 위치가 문서 끝을 넘는다: {meta.path} {locator} > L{len(lines)}")
    return lines[locator.start - 1:locator.end]
