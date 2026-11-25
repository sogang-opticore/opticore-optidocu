"""A5 뒤 — 요구사항 대응표 · 주관 담당의 회신 초안 수정 · 최종 승인 고정본 · 파일 내보내기(1.1.5).

- 대응표: 고객 요구마다 원문 인용(파일 · 위치) · 담당 부서 · 부서 회신 · 고객 회신에 넣은 문장 · 상태 · 남은 확인.
  A5 보고서와 워크플로 상태만 읽는다(모델을 부르지 않는다).
- 초안 수정: 주관 담당이 고친 글을 생성본과 따로 저장한다. 고친 글에 부서 회신 · 원문에 없는 수치가 생기거나
  회신 문장을 지우면 경고를 남긴다(저장은 막지 않는다 — 판단은 사람).
- 최종 승인: 승인한 글(고친 글이 있으면 그 글)을 SHA-256 과 함께 고정한다. 실제 발송은 시스템 밖의 일이다.
- 내보내기: 대응표 + 회신 초안을 Excel(.xlsx) · Word(.docx)로.
"""
from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime, timezone

STATUS = {"verified": "확인됨", "pending": "회신 대기", "needs_review": "재검토", "conflict": "부서 회신 상충",
          "source_conflict": "고객 원문 상충", "unassigned": "배정 없음"}
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _location(citation: dict) -> str:
    places = []
    for origin in citation.get("origins") or []:
        kind = origin.get("kind")
        if kind == "lines":
            places.append(origin.get("lines", ""))
        elif kind == "page":
            places.append(f"{origin.get('page')}쪽")
        elif kind == "cells":
            places.append(f"{origin.get('sheet', '')}!{origin.get('cells', '')}")
        elif kind == "paragraph":
            places.append(f"{origin.get('paragraph')}번째 문단")
        elif kind == "table":
            places.append(f"표 {origin.get('table')} · {origin.get('row')}행")
        elif kind == "svg_node":
            places.append(f"도면 노드 {origin.get('ordinal')}")
    return " · ".join(p for p in places if p)


def matrix(state: dict) -> list[dict]:
    """고객 요구별 대응표 행 — 화면 · 내보내기 · 평가가 같은 결과를 쓴다."""
    report = state.get("report") or {}
    requirements = {r["requirement_id"]: r for r in state.get("requirements", [])}
    points = {p["point_id"]: p for p in report.get("review_points", [])}
    rows = []
    for item in report.get("customer_items", []):
        requirement = requirements.get(item["requirement_id"], {})
        citations = [{"filename": c.get("filename", ""), "location": _location(c), "quote": c.get("quote", "")}
                     for c in requirement.get("citations", [])]
        relevant = [points[pid] for pid in item.get("point_ids", []) if pid in points]
        departments = list(dict.fromkeys(d for p in relevant for d in p.get("departments", [])))
        replies = []
        for point in relevant:
            for reviewer in point.get("reviewers", []):
                replies.append({"department": reviewer["department"], "status": reviewer.get("status", "pending"),
                                "quotes": reviewer.get("quotes", []), "point_id": point["point_id"]})
        notes = list(dict.fromkeys(reason for p in relevant for reason in p.get("requery", []) if reason))
        rows.append({"requirement_id": item["requirement_id"], "requirement": item.get("text", requirement.get("text", "")),
                     "citations": citations, "departments": departments, "replies": replies,
                     "released": [c["text"] for c in item.get("released_claims", [])],
                     "status": item["status"], "status_label": STATUS.get(item["status"], item["status"]),
                     "notes": notes})
    return rows


def customer_text(report: dict) -> str:
    edit = report.get("owner_edit")
    return edit["text"] if edit else report.get("customer_draft", "")


def edit_warnings(report: dict, text: str) -> list[str]:
    """고친 글을 생성본 · 공개 근거 문장과 대조한다. 경고는 저장을 막지 않는다."""
    released = [c["text"] for item in report.get("customer_items", []) for c in item.get("released_claims", [])]
    grounded = " ".join([report.get("customer_draft", ""), *released])
    known = set(_NUMBER.findall(grounded))
    warnings = []
    added = [n for n in dict.fromkeys(_NUMBER.findall(text)) if n not in known]
    if added:
        warnings.append("부서 회신에 없는 수치가 들어 있습니다: " + ", ".join(added))
    missing = [claim for claim in released if " ".join(claim.split()) not in " ".join(text.split())]
    if missing:
        warnings.append(f"부서가 확인한 회신 문장 {len(missing)}개가 빠졌거나 바뀌었습니다.")
    return warnings


def record_edit(report: dict, *, text: str, actor: str) -> dict:
    if (report.get("owner_decision") or {}).get("decision") == "approve_final":
        raise ValueError("최종 승인한 회신은 고칠 수 없습니다.")
    text = text.strip()
    if not text:
        raise ValueError("고친 회신 글이 비어 있습니다.")
    return {**report, "owner_edit": {"text": text, "edited_by": actor, "warnings": edit_warnings(report, text),
                                     "at": datetime.now(timezone.utc).isoformat()}}


def freeze_final(report: dict) -> dict:
    """approve_final 직후 — 승인한 글을 고정한다(뒤에 바뀌면 해시가 달라진다)."""
    decision = report.get("owner_decision") or {}
    if decision.get("decision") != "approve_final":
        return report
    text = customer_text(report)
    return {**report, "final_reply": {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest(),
                                      "approved_by": decision.get("actor"), "at": decision.get("at"),
                                      "edited": bool(report.get("owner_edit"))}}


def _cell(value) -> str:
    if isinstance(value, list):
        return "\n".join(str(v) for v in value if v)
    return str(value or "")


def _table(rows: list[dict]) -> list[list[str]]:
    head = ["요구 ID", "고객 요구", "원문(파일 · 위치 · 인용)", "담당 부서", "부서 회신", "고객 회신 문장", "상태", "남은 확인"]
    body = []
    for row in rows:
        body.append([row["requirement_id"], row["requirement"],
                     _cell([f"{c['filename']} {c['location']} — {c['quote']}".strip() for c in row["citations"]]),
                     _cell(row["departments"]),
                     _cell([f"{r['department']}({r['status']}): {' '.join(r['quotes'])}".strip() for r in row["replies"]]),
                     _cell(row["released"]), row["status_label"], _cell(row["notes"])])
    return [head, *body]


def export_xlsx(state: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    report = state.get("report") or {}
    book = Workbook()
    sheet = book.active
    sheet.title = "대응표"
    for row in _table(matrix(state)):
        sheet.append(row)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for column, width in zip("ABCDEFGH", (10, 40, 50, 16, 50, 50, 14, 40)):
        sheet.column_dimensions[column].width = width
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    draft = book.create_sheet("회신 초안")
    final = report.get("final_reply")
    draft.append(["상태", "최종 승인" if final else ("주관 담당 수정본" if report.get("owner_edit") else "생성 초안")])
    if final:
        draft.append(["승인", f"{final['approved_by']} · {final['at']} · SHA-256 {final['sha256'][:16]}"])
    for line in customer_text(report).splitlines():
        draft.append(["", line])
    draft.column_dimensions["B"].width = 100
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def export_docx(state: dict) -> bytes:
    from optidocu.evaluation.formats import to_docx

    report = state.get("report") or {}
    final = report.get("final_reply")
    blocks = [("h", "고객 회신" + (" — 최종 승인" if final else " — 초안"), 1)]
    if final:
        blocks.append(("p", f"승인 {final['approved_by']} · {final['at']} · SHA-256 {final['sha256'][:16]}"))
    blocks += [("p", line) for line in customer_text(report).splitlines() if line.strip()]
    blocks += [("h", "요구사항 대응표", 1), ("table", _table(matrix(state)))]
    return to_docx(f"RFQ 검토 결과 {state.get('intake_id', '')}", blocks)
