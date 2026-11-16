"""공통 구조(contracts)의 공용 칸 — 판 번호 · 어휘 · 시각 · 식별자 꼴을 이 파일 한 곳에 둔다(결정 Q6).

어휘는 데이터 · 팀 문서의 표기 그대로다(어디서 왔는지는 README 「칸의 근거」). 이름이 두 곳에 있으면 갈리므로
다른 모듈은 여기서 가져다 쓴다. 칸을 더하거나 값을 바꾸면 CONTRACT_VERSION 을 올린다(결정 Q7 · README 「판 바꾸기」).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, WithJsonSchema

CONTRACT_VERSION = "0.2"
ContractVersion = Literal["0.2"]

# ── 1.1.2 문서 처리의 어휘(0.1 에서 옮겨 왔다 — 값은 그대로)
Stage = Literal["intake", "collection", "pre_submission"]
ChunkKind = Literal["paragraph", "list_item", "table_row"]
HeaderForm = Literal["line", "table", "mixed", "none"]
Media = Literal["markdown", "svg"]
FailureReason = Literal[
    "not_found", "sha_mismatch", "excluded_path", "bad_path", "decode_error", "unsupported_format",
    "read_error",               # 여는 · 읽는 중의 OSError — 그 문서 한 건의 실패(팀원 리뷰 2026-11-16 1.1.2 ④)
]
SkipReason = Literal["svg_drawing"]
# 진단 — 실패는 아니지만 사람이 확인할 자리(원문은 버리지 않고 본문 · 조각에 남겼다). 팀원 리뷰(2026-11-16) 반영으로 더했다.
DiagnosticCode = Literal[
    "header_table_in_body",     # 줄 꼴 머리말 뒤 「항목 | 내용」 표에 문서번호가 없는데 머리말 이름이 섞였다 — 본문으로 두었다
    "table_cell_count",         # 표 행의 칸 수가 머리행과 다르다 — 칸을 버리지 않고 남겼다(열 이름 맞춤 확인)
    "oversize_chunk",           # 조각 글이 상한(max_chars)을 넘는다 — 한 줄 · 표 행 · 목록 항목은 자르지 않았다
]

# ── 사례
Split = Literal["development", "evaluation"]                    # stage-input-index.json · 근거답안의 split
CASE_KEY = r"^[DE]\d{2}$"                                       # D01–D08 개발 · E01–E16 평가

# ── 검토 · 회신 상태(T11)
ReviewStatus = Literal["확인", "조건부", "미확인", "대응 불가", "비적용"]   # 운영 기준 「검토 결과와 견적 발행」 표
ReplyStatus = Literal["회신", "부분회신", "미회신", "미요청"]              # 회신 취합 표의 「회신·상태」 · 「접수상태」 칸

# ── 근거답안(평가 자료)의 칸 어휘
ClaimType = Literal["직접사실", "계산파생", "조건부", "판단불가"]           # answer_claims[].type
Importance = Literal["필수", "선택"]                                     # rubric[].importance

# ── 회사 A 의 역할(운영 기준 「역할과 권한」 표의 역할 ID)
FunctionRole = Literal["A-SALES", "A-ENG", "A-QA", "A-BUY", "A-PLAN", "A-MGR"]

# ── 요구 ID(T3) — 근거답안 72세트의 요구 ID 357개를 잰 꼴 셋
RequirementIdForm = Literal["numbered", "row_label", "paragraph_line"]
NUMBERED_ID = re.compile(r"^R\d{2}$")          # 요구번호 칸 · 「R01:」 줄 머리(R01–R07 · 303개)
PARAGRAPH_ID = re.compile(r"^REQ-P?(\d+)$")     # 번호 없는 문단 — 숫자 = 그 문단의 줄 번호(REQ-P10 · REQ-10 · 30개)
REQUIREMENT_ID = r"^\S(?:.{0,38}\S)?$"          # 표 행 이름 꼴(ALT-DQ · 품번/도면 · 24개)도 받는다 — 앞뒤 빈칸 · 40자 넘김만 막는다

# ── 점검 결과의 지적 종류 — 요구사항 REQ-05 · REQ-09 · 아키텍처 validation 줄의 낱말
FindingKind = Literal[
    "미응답", "모호 응답", "상충 회신", "미회신 담당", "미해결 질의",
    "폐기 근거", "만료 근거", "다른 대상 근거",
    "개정 불일치", "승인 불일치", "인용 불일치",
    "필요한 승인", "근거 없는 확약", "위험 문구",
]

# ── 누가 만들었나(생성 정보) — llm 모델 · fixed 고정 응답(1.3.4 P3) · rule 규칙 코드 · human 사람
ProducerMethod = Literal["llm", "fixed", "rule", "human"]

# ── 식별자 꼴
LOCAL_ID = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"   # 근거 · 주장 · 질의 · 지적 ID(근거답안: C01 · D01-C-01 · Q1 · P-Q1 …)
SHA256 = r"^[0-9a-f]{64}$"
DATA_PATH = r"^datasets/automotive-rfq/\S+$"
REQUEST_LINE = r"^L\d{2}$"                          # 요청행(L01 · L02)

_KST = timedelta(hours=9)


def _kst_only(value: datetime) -> datetime:
    if value.utcoffset() != _KST:
        raise ValueError(f"시각은 +09:00(KST)이 붙은 값만 받는다: {value.isoformat()}")
    return value


KstDatetime = Annotated[
    AwareDatetime,
    AfterValidator(_kst_only),
    WithJsonSchema({"type": "string", "format": "date-time", "pattern": r"\+09:00$"}),
]


class Frozen(BaseModel):
    """모든 공통 구조의 바탕 — 모르는 칸은 막고(extra=forbid) 만든 뒤 바꾸지 않는다(frozen)."""

    model_config = ConfigDict(extra="forbid", frozen=True)


Text = Annotated[str, Field(min_length=1)]


def drop_defaults(data: object, model: BaseModel, names: tuple[str, ...]) -> object:
    """직렬화한 dict 에서 기본값(빈 목록 · None · 기본 수)인 새 칸을 뺀다 — 리뷰 반영(2026-11-16)으로 더한 칸이
    비어 있으면 그 전 결과와 바이트가 같도록. 읽을 때는 기본값으로 돌아오므로 왕복해도 같은 모델이다."""
    if isinstance(data, dict):
        fields = type(model).model_fields
        for name in names:
            if name in data and getattr(model, name) == fields[name].get_default(call_default_factory=True):
                del data[name]
    return data


def ensure_unique(ids: list[str], what: str) -> None:
    """ID 목록에 겹친 것이 있으면 ValueError — 모델 검증 안에서 부른다(어느 ID 가 겹쳤는지 앞의 셋을 보인다)."""
    dup = sorted({x for x in ids if ids.count(x) > 1})
    if dup:
        raise ValueError(f"겹친 {what}: {dup[:3]}")


def requirement_id_form(requirement_id: str) -> RequirementIdForm:
    """요구 ID 의 꼴 — R01 꼴이면 numbered, REQ-P10 꼴이면 paragraph_line, 그 밖은 row_label."""
    if NUMBERED_ID.match(requirement_id):
        return "numbered"
    if PARAGRAPH_ID.match(requirement_id):
        return "paragraph_line"
    return "row_label"


# ── 효력 기간의 뜻(팀원 리뷰 2026-11-16 1.1.1 ①) — 날짜가 비었을 때 「기간 제한 없음」과 「미상」을 가른다
EffectStatus = Literal["stated", "unbounded", "unknown"]
"""stated 기간을 적었다(시작 · 끝 가운데 하나 이상) · unbounded 기간 제한이 없다 · unknown 기간을 알 수 없다(확인 필요).
칸이 비어 있으면(None) 날짜로 뜻을 정한다 — 날짜가 있으면 stated, 둘 다 없으면 unbounded(패킷 규격의 null 은 「별도 효력
기간 없음」이다 · 공유판 머리말 「별도 날짜 없음」 · 「별도 기간 없음」). unknown 은 언제나 밝혀 적는다."""


def effect_status(effective_from: datetime | None, effective_until: datetime | None,
                  declared: EffectStatus | None = None) -> EffectStatus:
    if declared is not None:
        return declared
    return "stated" if effective_from is not None or effective_until is not None else "unbounded"


def check_effect_status(effective_from: datetime | None, effective_until: datetime | None,
                        declared: EffectStatus | None) -> None:
    """효력 칸 셋이 서로 맞는가 — stated 면 날짜가 하나 이상, unbounded · unknown 이면 날짜가 없다. 모델 검증 안에서 부른다."""
    if effective_from and effective_until and effective_until < effective_from:
        raise ValueError("효력 끝이 효력 시작보다 이르다")
    if declared is None:
        return
    dated = effective_from is not None or effective_until is not None
    if declared == "stated" and not dated:
        raise ValueError("effective_status=stated 인데 효력 날짜가 없다")
    if declared != "stated" and dated:
        raise ValueError(f"effective_status={declared} 인데 효력 날짜가 있다 — 날짜가 있으면 stated 다")


def in_effect(as_of: datetime, effective_from: datetime | None, effective_until: datetime | None,
              status: EffectStatus | None = None) -> bool:
    """판단 시각에 효력이 있는가 — 시작은 포함 · 끝은 포함하지 않는다(머리말 「효력 종료(미포함)」).
    효력 기간이 미상(unknown)이면 「있음」으로 보지 않는다(False — 지금 적용 근거로 쓰지 않고 확인한다)."""
    if status == "unknown":
        return False
    if effective_from is not None and as_of < effective_from:
        return False
    return effective_until is None or as_of < effective_until
