"""초안(draft) — 요구 하나에 대한 응답 초안 · 쓴 근거 · 생성 정보.

칸은 근거답안의 answer_claims(claim_id · judgment · type · evidence · calculation · uncertainty · alternative_question)와
questions(question_id · to/owner · question · impact · due · 관련 주장), 요구사항 문서 REQ-04 · REQ-09(대응표 · 문장별 근거 ·
전제 · 제외범위 · 미합의 · 부서 회신 · 미회신 담당 · 추가 질의), 평가 계획의 「생성 결과에 데이터셋 · 프롬프트 · 모델 · 실행 설정을
연결한다」에서 뽑았다. 검토 상태별로 초안이 갖춰야 할 것은 운영 기준 「검토 결과와 견적 발행」 표의 「허용되는 응답」 칸이다.
"""

from __future__ import annotations

from pydantic import Field, JsonValue, model_validator

from optidocu.contracts.common import (
    LOCAL_ID,
    REQUIREMENT_ID,
    ClaimType,
    FunctionRole,
    Frozen,
    KstDatetime,
    ProducerMethod,
    ReplyStatus,
    ReviewStatus,
    Text,
    ensure_unique,
)


class Calculation(Frozen):
    """계산 — 근거답안 calculation 의 다섯 칸 그대로(입력 · 결과는 계산마다 모양이 달라 JSON 값으로 둔다)."""

    formula: Text
    inputs: dict[str, JsonValue] | list[JsonValue]
    result: JsonValue
    rounding_policy: str | None = None
    unit: str | None = None


class Claim(Frozen):
    """초안의 주장(문장) 하나 — 근거답안 72세트의 주장 1,896개는 모두 근거가 하나 이상이다."""

    claim_id: str = Field(pattern=LOCAL_ID)
    judgment: Text
    type: ClaimType
    evidence_ids: list[str] = Field(min_length=1)
    calculation: Calculation | None = None
    uncertainty: str | None = None
    alternative_question: str | Calculation | None = None

    @model_validator(mode="after")
    def _type_rules(self) -> Claim:
        ensure_unique(self.evidence_ids, "근거 ID")
        if self.type == "계산파생" and self.calculation is None:
            raise ValueError("계산파생 주장에는 계산(calculation)이 있어야 한다")
        if self.type == "판단불가" and not (self.uncertainty or self.alternative_question):
            raise ValueError("판단불가 주장에는 불확실성(uncertainty)이나 대신 물을 것(alternative_question)이 있어야 한다")
        return self


class Question(Frozen):
    """추가 질의 — 누구에게 · 무엇을 · 왜(영향) · 언제까지 · 어느 주장에서 나왔나."""

    question_id: str = Field(pattern=LOCAL_ID)
    to: Text
    question: Text
    impact: str = ""
    due: KstDatetime | None = None
    claim_ids: list[str] = Field(default_factory=list)


class FunctionReply(Frozen):
    """부서 회신 하나 — 받았는가(회신 상태)와 그 회신의 판단(검토 상태)을 따로 둔다(회신 취합 표의 「회신·상태」 칸)."""

    function: FunctionRole
    reply_status: ReplyStatus
    review_status: ReviewStatus | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    note: str = ""

    @model_validator(mode="after")
    def _no_reply_no_judgment(self) -> FunctionReply:
        if self.reply_status in ("미회신", "미요청") and self.review_status is not None:
            raise ValueError(f"회신이 없는 담당({self.function} · {self.reply_status})의 검토 상태를 채우지 않는다")
        return self


class OpenItem(Frozen):
    """남은 것 하나 — 고객 응답양식 「미해결 항목과 후속조치」 표(사유 · 필요 조치 · 담당자·역할 · 회신·해소 기한 · 처리상태)."""

    reason: Text
    action: str = ""
    owner: str = ""
    due: KstDatetime | None = None
    state: str = ""


class Provenance(Frozen):
    """생성 정보 — 누가(모델 · 고정 응답 · 규칙 · 사람) 어떤 프롬프트 · 설정으로 언제 만들었나."""

    method: ProducerMethod
    model: str | None = None
    prompt_id: str | None = None
    prompt_version: str | None = None
    settings: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    produced_at: KstDatetime | None = None

    @model_validator(mode="after")
    def _model_named(self) -> Provenance:
        if self.method == "llm" and not self.model:
            raise ValueError("모델이 만든 결과(method=llm)에는 모델 이름(model)이 있어야 한다")
        return self


class Draft(Frozen):
    """요구 하나의 응답 초안 — 검토 상태 · 초안 글 · 문장별 근거 · 부서 회신 · 질의 · 전제 · 제외범위 · 남은 것.

    고객 응답양식의 「A 답변」 표(요구항목번호 · 검토결과 · 답변·조건·대안 · 관련 견적행 · 예외·질의번호 ·
    제출 가능한 근거 문서·개정·위치)를 채울 수 있는 칸이다.
    """

    requirement_id: str = Field(pattern=REQUIREMENT_ID)
    review_status: ReviewStatus
    text: Text
    quote_lines: list[Text] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    replies: list[FunctionReply] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    assumptions: list[Text] = Field(default_factory=list)
    exclusions: list[Text] = Field(default_factory=list)
    open_items: list[OpenItem] = Field(default_factory=list)
    generation: Provenance

    @model_validator(mode="after")
    def _links(self) -> Draft:
        claim_ids = [c.claim_id for c in self.claims]
        ensure_unique(claim_ids, "주장 ID")
        ensure_unique([q.question_id for q in self.questions], "질의 ID")
        ensure_unique([r.function for r in self.replies], "회신 담당")
        known = set(claim_ids)
        for q in self.questions:
            stray = sorted(set(q.claim_ids) - known)
            if stray:
                raise ValueError(f"질의 {q.question_id} 가 이 초안에 없는 주장을 가리킨다: {stray[:3]}")
        s = self.review_status
        if s != "미확인" and not self.claims:
            raise ValueError(f"검토 상태 「{s}」의 초안에는 근거가 있는 주장(claims)이 하나 이상 있어야 한다")
        if s == "조건부" and not (self.assumptions or any(c.type == "조건부" for c in self.claims)):
            raise ValueError("검토 상태 「조건부」의 초안에는 전제(assumptions)나 조건부 주장이 있어야 한다")
        if s == "미확인" and not (self.questions or self.open_items):
            raise ValueError("검토 상태 「미확인」의 초안에는 질의(questions)나 남은 것(open_items)이 있어야 한다")
        return self
