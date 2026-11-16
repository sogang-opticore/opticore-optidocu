"""점검 결과(check result) — 요구 하나의 초안을 검사한 결과: 상태 · 지적 · 근거 대조.

지적 종류(common.FindingKind)는 요구사항 문서 REQ-05 · REQ-09 와 아키텍처 문서의 validation 줄 낱말이다.
상태는 검토 상태 어휘(확인 · 조건부 · 미확인 · 대응 불가 · 비적용) 하나로 — 초안이 적은 상태와 근거가 뒷받침하는 상태를 따로 둔다.
"""

from __future__ import annotations

from pydantic import Field, model_validator

from optidocu.contracts.common import (
    LOCAL_ID,
    REQUIREMENT_ID,
    FindingKind,
    FunctionRole,
    Frozen,
    ReviewStatus,
    Text,
    ensure_unique,
)
from optidocu.contracts.drafts import Provenance


class Finding(Frozen):
    """지적 하나 — 무엇이 문제인가(종류 · 글) · 어느 주장 · 근거 · 담당 · 확인할 일."""

    finding_id: str = Field(pattern=LOCAL_ID)
    kind: FindingKind
    message: Text
    claim_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    function: FunctionRole | None = None
    action: str = ""

    @model_validator(mode="after")
    def _function(self) -> Finding:
        if self.kind == "미회신 담당" and self.function is None:
            raise ValueError("「미회신 담당」 지적에는 담당 기능(function)이 있어야 한다")
        return self


class EvidenceCheck(Frozen):
    """근거 대조 한 건 — 패킷 안인가 · 인용 글이 원문과 같은가 · 판단 시각에 효력이 있는가 · 대상이 맞는가(모르면 비운다)."""

    evidence_id: str = Field(pattern=LOCAL_ID)
    in_packet: bool | None = None
    literal_matches: bool | None = None
    in_effect: bool | None = None
    target_matches: bool | None = None
    note: str = ""


class CheckResult(Frozen):
    """요구 하나의 점검 결과."""

    requirement_id: str = Field(pattern=REQUIREMENT_ID)
    draft_status: ReviewStatus | None = None
    supported_status: ReviewStatus | None = None
    findings: list[Finding] = Field(default_factory=list)
    evidence_checks: list[EvidenceCheck] = Field(default_factory=list)
    checker: Provenance

    @model_validator(mode="after")
    def _ids(self) -> CheckResult:
        ensure_unique([f.finding_id for f in self.findings], "지적 ID")
        ensure_unique([e.evidence_id for e in self.evidence_checks], "근거 대조의 근거 ID")
        return self
