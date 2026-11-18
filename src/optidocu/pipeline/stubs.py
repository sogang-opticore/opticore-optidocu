"""실제 모델 없이 연결을 확인하는 고정 응답. 검색·업무 판단·성능 평가가 아니다."""

from __future__ import annotations

from optidocu.contracts import (
    CheckResult, ChunkSet, Draft, Evidence, Finding, OpenItem, PacketResult,
    Provenance, Requirement, SourceSpan, LineSpan,
)
from optidocu.pipeline.runner import Stage

_STUB_TEXT = "[STUB] 단계 연결 확인용 고정 응답입니다. 실제 요구 추출·검색·업무 판단을 수행하지 않았습니다."


def _extract(result: PacketResult, chunks: ChunkSet) -> PacketResult:
    # Prefer a body paragraph in this request; the requirement is visibly a placeholder.
    candidates = sorted(chunks.chunks, key=lambda c: (
        c.doc.world_id != chunks.world_id,
        not c.doc.doc_id.startswith(chunks.request_id),
        c.kind == "table_row",
        c.chunk_id,
    ))
    metadata = {meta.doc.key: meta for meta in chunks.documents}
    for chunk in candidates:
        # Table text and Markdown links are normalized by ingestion. They are not
        # verbatim source quotations, so this source-free stub uses a plain first line.
        if chunk.kind == "table_row" or chunk.refs:
            continue
        literal = chunk.text.split("\n", 1)[0]
        if literal.lstrip().startswith("|"):
            continue
        requirement_id, form = f"REQ-P{chunk.locator.start}", "paragraph_line"
        meta = metadata[chunk.doc.key]
        source = SourceSpan(doc=chunk.doc, path=meta.path, sha256=meta.sha256,
                            locator=LineSpan(start=chunk.locator.start, end=chunk.locator.start),
                            literal=literal, chunk_ids=[chunk.chunk_id])
        requirement = Requirement(
            requirement_id=requirement_id, id_form=form,
            request_id=result.request_id, request_rev=result.request_rev,
            category="[STUB] 연결 확인", text=_STUB_TEXT, source=source,
            missing_info=["[STUB] 실제 요구사항은 요구 추출 모듈 연결 뒤 생성됩니다."],
        )
        return result.replace(requirements=[requirement])
    raise ValueError("The fixed-response demo needs a text chunk.")


def _retrieve(result: PacketResult, chunks: ChunkSet) -> PacketResult:
    req = result.requirements[0]
    meta = next(meta for meta in chunks.documents if meta.doc.key == req.source.doc.key)
    evidence = Evidence(
        evidence_id="STUB-E1", requirement_id=req.requirement_id, source=req.source,
        method="fixed", reason="[STUB] 선택한 입력 위치를 연결했습니다. 관련성 검색은 실행하지 않았습니다.",
        effective_from=meta.effective_from, effective_until=meta.effective_until,
        target=meta.target,
    )
    return result.replace(evidence=[evidence])


def _assess(result: PacketResult, _chunks: ChunkSet) -> PacketResult:
    # The existing contract has no standalone assessment field. A future module can
    # prepare drafts/replies with the same contract; the placeholder makes no judgments.
    return result.replace()


def _draft(result: PacketResult, _chunks: ChunkSet) -> PacketResult:
    draft = Draft(
        requirement_id=result.requirements[0].requirement_id,
        review_status="미확인", text=_STUB_TEXT,
        generation=Provenance(method="fixed", settings={"stub": True}),
        open_items=[OpenItem(reason="[STUB] 실제 초안 생성 모듈이 연결되지 않았습니다.",
                             action="실제 모듈 연결 후 담당자가 결과를 검토합니다.")],
    )
    return result.replace(drafts=[draft])


def _validate(result: PacketResult, _chunks: ChunkSet) -> PacketResult:
    check = CheckResult(
        requirement_id=result.requirements[0].requirement_id,
        draft_status="미확인", supported_status=None,
        checker=Provenance(method="fixed", settings={"stub": True}),
        findings=[Finding(finding_id="STUB-F1", kind="미해결 질의",
                          message="[STUB] 형식 연결만 확인했습니다. 의미상 검증은 수행하지 않았습니다.",
                          evidence_ids=["STUB-E1"], action="검증 모듈 연결 후 다시 검토합니다.")],
    )
    return result.replace(checks=[check])


def fixed_stages() -> tuple[Stage, ...]:
    return (
        Stage("extraction", _extract), Stage("retrieval", _retrieve),
        Stage("assessment", _assess), Stage("draft", _draft), Stage("validation", _validate),
    )
