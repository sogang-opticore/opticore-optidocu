"""문서 처리 실행 — 패킷을 조각 묶음 JSON 으로.

    python -m optidocu.ingestion D01 intake          → artifacts/chunks/D01-intake.json
    python -m optidocu.ingestion --all               → 패킷 전부 + artifacts/chunks/summary.json
    python -m optidocu.ingestion --all --check       → 쓰지 않고, 이미 있는 결과와 바이트가 같은지만 본다

종료 코드 — 처리 성공과 재현 일치를 따로 알린다(팀원 리뷰 2026-11-16 1.1.2 ④):
    0 성공(실패 문서 0 · --check 면 모두 같다)
    1 실패 문서가 있다(없음 · 지문 불일치 · 읽기 오류 … — --check 에서도 같다)
    2 패킷 · 인자 오류(패킷 자체를 믿을 수 없어 거기서 멈춘다)
    3 --check 에서 바이트가 다르다(실패 문서 0)
    4 --check 에서 바이트가 다르고 실패 문서도 있다
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from optidocu.contracts.documents import CONTRACT_VERSION
from optidocu.ingestion.build import PacketStats, build_chunk_set, serialize
from optidocu.ingestion.packet import STAGES, PacketError, list_packets
from optidocu.ingestion.splitter import MAX_CHARS


def _row(packet_id: str, data: bytes, cs, st: PacketStats) -> dict:
    return {
        "packet_id": packet_id, "output_sha256": hashlib.sha256(data).hexdigest(), "documents": st.documents,
        "markdown": st.markdown, "chunks": st.chunks, "kinds": dict(sorted(st.kinds.items())),
        "skipped": dict(sorted(st.skipped.items())), "failures": dict(sorted(st.failures.items())),
        "header_forms": dict(sorted(st.header_forms.items())), "header_key_mismatch": st.header_key_mismatch,
        "empty_table_rows": st.empty_rows, "split_paragraphs": st.split_paragraphs,
        "oversize_lines": st.oversize_lines, "oversize_rows": st.oversize_rows, "oversize_items": st.oversize_items,
        "longest_chunk_chars": st.longest,
        "opened": st.opened, "opened_excluded": st.opened_excluded,
        "diagnostics": dict(sorted(st.diagnostics.items())),
    }


def _line(r: dict) -> str:
    k = r["kinds"]
    return (f"{r['packet_id']}: 문서 {r['documents']} · 조각 {r['chunks']}"
            f"(문단 {k.get('paragraph', 0)} · 목록 {k.get('list_item', 0)} · 표 행 {k.get('table_row', 0)})"
            f" · 건너뜀 {sum(r['skipped'].values())} · 실패 {sum(r['failures'].values())}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m optidocu.ingestion", description="패킷을 조각 묶음 JSON 으로")
    ap.add_argument("case", nargs="?", help="사례(D01 · E16 …)")
    ap.add_argument("stage", nargs="?", choices=STAGES, help="시점")
    ap.add_argument("--all", action="store_true", help="저장소의 패킷 전부")
    ap.add_argument("--root", default=".", help="저장소 뿌리(기본: 지금 폴더)")
    ap.add_argument("--out", help="결과 폴더(기본: <root>/artifacts/chunks)")
    ap.add_argument("--max-chars", type=int, default=MAX_CHARS, help=f"문단 조각 상한(기본 {MAX_CHARS})")
    ap.add_argument("--check", action="store_true", help="쓰지 않고 이미 있는 결과와 바이트가 같은지만 본다")
    a = ap.parse_args(argv)
    root = Path(a.root)
    if a.all == bool(a.case or a.stage) or (a.case and not a.stage):
        ap.print_usage(sys.stderr)
        print("사례와 시점을 함께 주거나 --all 하나만 준다", file=sys.stderr)
        return 2
    targets = list_packets(root) if a.all else [(a.case, a.stage)]
    out = Path(a.out) if a.out else root / "artifacts/chunks"
    rows, docs, chunk_ids, differ = [], set(), set(), []
    for case, stage in targets:
        try:
            cs, st = build_chunk_set(root, case, stage, a.max_chars)
        except PacketError as err:
            print(f"✘ {case}-{stage}: {err}", file=sys.stderr)
            return 2
        data = serialize(cs)
        path = out / f"{cs.packet_id}.json"
        if a.check:
            if not path.is_file() or path.read_bytes() != data:
                differ.append(path.name)
        else:
            out.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        docs.update(d.doc.key for d in cs.documents)
        chunk_ids.update(c.chunk_id for c in cs.chunks)
        rows.append(_row(cs.packet_id, data, cs, st))
        print(_line(rows[-1]))
    total = Counter()
    for r in rows:
        total.update({"documents": r["documents"], "chunks": r["chunks"], "skipped": sum(r["skipped"].values()),
                      "failures": sum(r["failures"].values()), "opened_excluded": r["opened_excluded"]})
    summary = {"contract_version": CONTRACT_VERSION, "max_chars": a.max_chars, "packets": len(rows),
               "distinct_documents": len(docs), "distinct_chunks": len(chunk_ids), "totals": dict(sorted(total.items())),
               "rows": rows}
    print(f"합계: 패킷 {len(rows)} · 문서 {total['documents']}(서로 다른 문서 {len(docs)}) · 조각 {total['chunks']}"
          f"(서로 다른 조각 {len(chunk_ids)}) · 건너뜀 {total['skipped']} · 실패 {total['failures']}")
    if a.all:
        blob = (json.dumps(summary, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
        spath = out / "summary.json"
        if a.check:
            if not spath.is_file() or spath.read_bytes() != blob:
                differ.append(spath.name)
        else:
            spath.write_bytes(blob)
    failed = total["failures"] > 0
    if a.check:
        print(f"다시 실행 — 바이트가 같은 파일 {len(rows) + a.all - len(differ)} / {len(rows) + a.all}"
              + (f" · 다른 것 {differ[:5]}" if differ else "") + (f" · 실패 문서 {total['failures']}" if failed else ""))
        if differ:
            return 4 if failed else 3
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
