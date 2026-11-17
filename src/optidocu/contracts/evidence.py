"""근거(evidence) — 요구에 붙는 문서 조각 참조. 원문 인용(SourceSpan)은 요구사항의 출처에도 쓴다.

근거답안(evaluation/…/answer-rubric.json)의 근거 한 건은 path · doc_id · revision · sha256 · line_start · line_end ·
literal 일곱 칸이다(19,248건 모두 같은 꼴). 공통 구조는 이것을 1.1.2 의 문서 참조(DocRef) · 원문 위치(LineSpan) ·
조각 ID 로 잇는다 — 인용 글(literal)은 원문의 그 줄들(줄바꿈으로 이은 것) 안에 그대로 있어야 한다(검사 명령 --root).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from optidocu.contracts.common import (
    DATA_PATH,
    LOCAL_ID,
    REQUIREMENT_ID,
    SHA256,
    EffectStatus,
    Frozen,
    KstDatetime,
    Text,
    check_effect_status,
    ensure_unique,
)
from optidocu.contracts.documents import DocRef, LineSpan


class SourceSpan(Frozen):
    """원문 인용 — 어느 문서(세계 · 문서번호 · 개정)의 몇째 줄을 그대로 옮긴 글인가."""

    doc: DocRef
    path: str = Field(pattern=DATA_PATH)
    sha256: str = Field(pattern=SHA256)
    locator: LineSpan
    literal: Text
    chunk_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _chunks(self) -> SourceSpan:
        ensure_unique(self.chunk_ids, "조각 ID")
        for cid in self.chunk_ids:
            key, _, loc = cid.rpartition("#")
            if key != self.doc.key:
                raise ValueError(f"다른 문서의 조각이다: {cid!r} (문서 {self.doc.key})")
            span = LineSpan.parse(loc)
            if span.end < self.locator.start or span.start > self.locator.end:
                raise ValueError(f"조각 {cid!r} 이 인용 범위 {self.locator} 와 겹치지 않는다")
        return self


class Evidence(Frozen):
    """근거 한 건 — 요구 하나에 붙은 원문 인용 + 검색 점수 · 효력. 초안의 주장은 evidence_id 로 이것을 가리킨다.

    요구 · 근거 연결(팀원 리뷰 2026-11-16 1.1.1 ③): 근거는 요구 하나(requirement_id)의 것이다. 여러 요구가 함께 쓰는
    공통 근거는 shared_with 에 그 요구들을 밝힌다 — 초안 · 점검은 자기 요구의 근거나 자기에게 공유된 근거만 가리킨다.
    """

    evidence_id: str = Field(pattern=LOCAL_ID)
    requirement_id: str | None = None
    shared_with: list[Annotated[str, Field(pattern=REQUIREMENT_ID)]] = Field(default_factory=list)
    source: SourceSpan
    score: float | None = Field(default=None, allow_inf_nan=False)
    rank: int | None = Field(default=None, ge=1)
    method: str | None = None
    reason: str = ""
    effective_from: KstDatetime | None = None
    effective_until: KstDatetime | None = None
    effective_status: EffectStatus | None = None
    target: str | None = None
    in_effect: bool | None = None

    @property
    def has_effect_basis(self) -> bool:
        """효력 판정의 바탕(날짜나 기간의 뜻)을 적었는가 — 날짜도 뜻도 없으면 「제한 없음」인지 「미상」인지 모른다."""
        return self.effective_from is not None or self.effective_until is not None or self.effective_status is not None

    def serves(self, requirement_id: str) -> bool:
        """이 근거를 그 요구의 초안 · 점검이 가리켜도 되는가 — 그 요구의 근거이거나 그 요구에 공유됐다."""
        return requirement_id == self.requirement_id or requirement_id in self.shared_with

    @model_validator(mode="after")
    def _shared(self) -> Evidence:
        ensure_unique(self.shared_with, "공유 요구 ID")
        if self.shared_with and self.requirement_id is None:
            raise ValueError("공유 근거(shared_with)에도 주인 요구(requirement_id)가 있어야 한다")
        if self.requirement_id in self.shared_with:
            raise ValueError(f"공유 요구에 주인 요구 {self.requirement_id} 를 또 적었다")
        return self

    @model_validator(mode="after")
    def _effective(self) -> Evidence:
        check_effect_status(self.effective_from, self.effective_until, self.effective_status)
        if self.in_effect is not None and not self.has_effect_basis:
            raise ValueError("효력 판정(in_effect)을 적었으면 그 바탕을 적는다 — 효력 날짜, 날짜가 없으면 "
                             "effective_status(unbounded 기간 제한 없음 · unknown 미상)")
        return self
