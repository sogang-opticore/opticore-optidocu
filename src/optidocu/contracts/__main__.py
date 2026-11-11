"""공통 구조 명령 — 형식 검사와 JSON Schema 내보내기.

    python -m optidocu.contracts validate <파일…> [--chunks <조각 묶음 파일 · 폴더>] [--root <저장소 뿌리>]
    python -m optidocu.contracts schema [--check] [--out <폴더>]

validate 종료 코드: 0 모두 통과 · 1 형식이 틀린 파일이 있다 · 2 파일을 읽을 수 없다(없음 · JSON 아님) · 인자 오류.
schema 종료 코드: 0 썼다(--check 면 모두 같다) · 1 --check 에서 다른 파일이 있다.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from optidocu.contracts import schema
from optidocu.contracts.validate import check_file, summary

SHOW = 20


def _validate(a: argparse.Namespace) -> int:
    reports = [check_file(Path(p), chunks=a.chunks, root=a.root) for p in a.files]
    for rep in reports:
        if rep.ok:
            if not a.quiet:
                print(f"✓ {rep.path} — {summary(rep)}")
            continue
        print(f"✘ {rep.path} — {'읽을 수 없다' if rep.unreadable else f'틀린 곳 {len(rep.problems)}'}")
        for p in rep.problems[:SHOW]:
            print(f"    {p}")
        if len(rep.problems) > SHOW:
            print(f"    … 외 {len(rep.problems) - SHOW}")
    bad = [r for r in reports if not r.ok]
    print(f"합계: 파일 {len(reports)} · 통과 {len(reports) - len(bad)} · 실패 {len(bad)}")
    if any(r.unreadable for r in reports):
        return 2
    return 1 if bad else 0


def _schema(a: argparse.Namespace) -> int:
    out = Path(a.out) if a.out else schema.SCHEMA_DIR
    if a.check:
        diff = schema.differing(out)
        print("같다 — 스키마 파일이 모델과 바이트까지 같다" if not diff else f"다르다 — {diff} · 다시 짓기: python -m optidocu.contracts schema")
        return 1 if diff else 0
    for path in schema.write_all(out):
        print(f"썼다 — {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m optidocu.contracts", description="공통 구조 — 형식 검사 · JSON Schema")
    sub = ap.add_subparsers(dest="command")
    v = sub.add_parser("validate", help="파일이 공통 구조에 맞는지 검사한다")
    v.add_argument("files", nargs="+", help="검사할 JSON 파일(조각 묶음 · 패킷 단위 결과)")
    v.add_argument("--chunks", help="패킷 단위 결과를 대조할 조각 묶음 파일 또는 그 폴더(<packet_id>.json)")
    v.add_argument("--root", help="원문을 대조할 저장소 뿌리(인용 글 · 지문 · 요구 ID 자리)")
    v.add_argument("--quiet", action="store_true", help="통과한 파일은 찍지 않는다")
    s = sub.add_parser("schema", help="JSON Schema 를 모델에서 지어 쓴다")
    s.add_argument("--check", action="store_true", help="쓰지 않고 지금 파일이 모델과 같은지만 본다")
    s.add_argument("--out", help=f"쓸 폴더(기본 {schema.SCHEMA_DIR})")
    try:
        a = ap.parse_args(argv)
    except SystemExit as stop:
        return 2 if stop.code else 0
    if a.command is None:
        ap.print_usage(sys.stderr)
        return 2
    return _validate(a) if a.command == "validate" else _schema(a)


if __name__ == "__main__":
    sys.exit(main())
