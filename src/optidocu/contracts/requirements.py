"""요구사항(requirement) — RFQ 에서 뽑은 요구 하나. 요구 ID 의 꼴(T3)은 데이터를 잰 셋이다(common.RequirementIdForm).

- numbered — 요구번호 칸 · 줄 머리의 `R01` 꼴(요구 표 `| R01 | 분야 | 요구 |` · 사양서 `R01: …`)
- row_label — 번호 없는 요구 표의 행 이름(`ALT-DQ` · `품번/도면`)
- paragraph_line — 번호도 행 이름도 없는 문단 · `REQ-P<줄 번호>`(근거답안의 꼴 · `REQ-<줄 번호>` 도 있다)
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from optidocu.contracts.common import (
    PARAGRAPH_ID,
    REQUEST_LINE,
    REQUIREMENT_ID,
    FunctionRole,
    Frozen,
    Importance,
    KstDatetime,
    RequirementIdForm,
    Text,
    requirement_id_form,
)
from optidocu.contracts.evidence import SourceSpan

RequestLine = Annotated[str, Field(pattern=REQUEST_LINE)]


def id_head(literal: str) -> str:
    """인용 글의 머리 — 표 행이면 첫 칸, 아니면 첫 줄 그대로."""
    first = literal.split("\n", 1)[0].strip()
    if first.startswith("|"):
        return first.strip("|").split("|", 1)[0].strip()
    return first


class Requirement(Frozen):
    """요구 하나 — ID · 원문 위치 · 분류 · 담당 기능 · 필수 여부 · 누락 정보(요구사항 문서 REQ-02).

    고객 응답양식의 「고객 요구」 표(요구항목번호 · 요청행·품번·도면개정 · 요구 내용 · 요구 문서·개정·위치 · 적용 단계 ·
    답변·제출기한)의 칸이 여기에 모두 있다.
    """

    requirement_id: str = Field(pattern=REQUIREMENT_ID)
    id_form: RequirementIdForm
    request_id: Text
    request_rev: Text
    request_lines: list[RequestLine] = Field(default_factory=list)
    category: str = ""
    text: Text
    source: SourceSpan
    application_stage: str = ""
    answer_due: KstDatetime | None = None
    owner_function: FunctionRole | None = None
    support_functions: list[FunctionRole] = Field(default_factory=list)
    importance: Importance | None = None
    missing_info: list[Text] = Field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.request_id}/{self.request_rev}#{self.requirement_id}"

    @model_validator(mode="after")
    def _form(self) -> Requirement:
        want = requirement_id_form(self.requirement_id)
        if self.id_form != want:
            raise ValueError(f"요구 ID {self.requirement_id!r} 의 꼴은 {want} 다(id_form={self.id_form})")
        literal = self.source.literal.split("\n", 1)[0].strip()
        if self.id_form == "paragraph_line":
            number = int(PARAGRAPH_ID.match(self.requirement_id).group(1))
            if number != self.source.locator.start:
                raise ValueError(f"문단 요구 ID 의 숫자는 그 문단의 줄 번호다: {self.requirement_id} ≠ L{self.source.locator.start}")
            if literal.startswith("|"):
                raise ValueError("표 행의 요구는 문단 꼴 ID(REQ-P…)가 아니라 그 행의 이름 · 번호를 쓴다")
        else:
            head = id_head(self.source.literal)
            if not (head == self.requirement_id or head.startswith(self.requirement_id + ":")):
                raise ValueError(f"요구 ID {self.requirement_id!r} 가 인용 글의 머리({head[:20]!r})에 없다")
        if self.owner_function and self.owner_function in self.support_functions:
            raise ValueError("주검토 기능을 함께 확인할 기능에 또 적었다")
        return self

