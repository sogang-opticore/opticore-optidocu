"""질의응답 검색 설정 — 검색 범위와 검색기 두 개(과거 업무 이력 · 현재 RFQ)의 파라미터.

값을 코드에 박지 않는다. 읽는 차례는 ① 이 파일의 기본값 → ② 설정 파일(`configs/b-pipeline/retrieval.json` · 다른 파일은
`OPTIDOCU_QA_RETRIEVAL_CONFIG`) → ③ 환경 변수 `OPTIDOCU_QA_<묶음>_<이름>`(예: `OPTIDOCU_QA_RFQ_TOP_K=8`) → ④ 호출마다
넘긴 값(`override` — 실험 · `/api/v1/qa/retrieve`). 뒤가 앞을 덮는다.

검색 범위(scope) — 사용자가 화면 토글 둘(현재 RFQ · 과거 업무 이력)로 고른다.
- history: 과거 업무 이력(과거 배정 · 과거 회신 · 사내 문서)만. 과거에 어떻게 했는지를 묻는 질문.
- rfq:     현재 RFQ(고객이 보낸 원문 · 첨부)만. 이번 RFQ 자체를 묻는 질문.
- both:    둘을 따로 찾아(검색기 둘 · 한 풀에 섞지 않는다) 출처를 밝혀 함께 넘긴다. 지금 업무를 과거 사례에 비춰 묻는 질문.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Mapping

SCOPES = ("history", "rfq", "both")
SCOPE_LABEL = {"history": "과거 업무 이력", "rfq": "현재 RFQ", "both": "현재 RFQ + 과거 업무 이력"}
ORIGIN_LABEL = {"current_rfq": "현재 RFQ", "history": "과거 업무 이력"}


@dataclass(frozen=True)
class RetrieverParams:
    """검색기 하나의 파라미터. 검색 조각 = 등록 조각(문단 · 목록 항목 · 표 행)을 다시 묶은 것."""

    top_k: int = 5                 # 모델에 넘기는 검색 조각 수(범위가 both 면 both_*_top_k)
    rrf_k: int = 60                # 결합 순위(RRF) 상수 — 점수 = Σ 무게 / (rrf_k + 순위)
    dense_weight: float = 1.0      # 의미(E5) 순위의 무게
    sparse_weight: float = 1.0     # 낱말(BM25) 순위의 무게
    code_weight: float = 1.0       # 품번 · 도면 · 규격 번호 순위의 무게
    chunk_size: int = 0            # 검색 조각 글자 수 상한. 0 = 등록 조각 그대로(다시 묶지 않음)
    chunk_overlap: int = 0         # 이웃 검색 조각이 겹치는 글자 수(조각 단위로 — 조각 가운데를 자르지 않는다)
    table_atomic: bool = True      # 표는 한 검색 조각으로(행 가운데 · 표 가운데에서 자르지 않고, 본문과 섞지 않는다)
    table_max_chars: int = 2400    # 이보다 큰 표만 행 경계에서 나눈다(행마다 머리행이 붙어 있다)
    per_document: int = 2          # 한 문서에서 고르는 검색 조각 수 상한. 0 = 묶지 않음
    case_focus: bool = True        # 질문이 부른 과거 사례 안에서 먼저 찾는다(과거 업무 이력 검색기에만 듣는다)
    case_route: bool = True        # 번호 없이 묘사한 과거 사례도 메타데이터 정렬로 확실하면 골라 먼저 찾는다(case_focus 가 켜졌을 때)
    header_chunks: int = 0         # 문서 머리말(제목 · 문서번호 · 발행 줄) 조각을 몇 개까지 고르나(현재 RFQ 검색기에만 듣는다)

    def check(self, name: str) -> RetrieverParams:
        if not 1 <= self.top_k <= 50:
            raise ValueError(f"{name}.top_k 는 1 ~ 50 이어야 합니다.")
        if not 1 <= self.rrf_k <= 10000:
            raise ValueError(f"{name}.rrf_k 는 1 ~ 10000 이어야 합니다.")
        weights = (self.dense_weight, self.sparse_weight, self.code_weight)
        if any(w < 0 or w > 100 for w in weights) or not any(weights[:2]):
            raise ValueError(f"{name} 의 순위 무게는 0 ~ 100 이고 의미 · 낱말 가운데 하나는 0 보다 커야 합니다.")
        if not 0 <= self.chunk_size <= 20000:
            raise ValueError(f"{name}.chunk_size 는 0 ~ 20000 이어야 합니다.")
        if self.chunk_overlap < 0 or (self.chunk_size and self.chunk_overlap >= self.chunk_size):
            raise ValueError(f"{name}.chunk_overlap 은 0 이상이고 chunk_size 보다 작아야 합니다.")
        if not 200 <= self.table_max_chars <= 50000:
            raise ValueError(f"{name}.table_max_chars 는 200 ~ 50000 이어야 합니다.")
        if not 0 <= self.per_document <= 50:
            raise ValueError(f"{name}.per_document 는 0 ~ 50 이어야 합니다.")
        if not 0 <= self.header_chunks <= 50:
            raise ValueError(f"{name}.header_chunks 는 0 ~ 50 이어야 합니다.")
        return self

    @property
    def weights(self) -> tuple[float, float, float]:
        return (self.dense_weight, self.sparse_weight, self.code_weight)

    @property
    def regrouped(self) -> bool:
        """등록 조각을 다시 묶는가(크기 상한이 있거나 표를 통째로 둔다)."""
        return self.chunk_size > 0 or self.table_atomic


# NUM5 개발셋에서 고정한 과거·현재 검색 설정.
HISTORY_DEFAULT = RetrieverParams(top_k=6, rrf_k=20, sparse_weight=2, chunk_size=400, per_document=0, table_atomic=False)
RFQ_DEFAULT = RetrieverParams(top_k=6, chunk_size=400, chunk_overlap=80, per_document=0)


@dataclass(frozen=True)
class QaSettings:
    history: RetrieverParams = HISTORY_DEFAULT
    rfq: RetrieverParams = RFQ_DEFAULT
    both_history_top_k: int = 3      # 범위가 both 일 때 과거 업무 이력에서 가져오는 검색 조각 수
    both_rfq_top_k: int = 6          # 범위가 both 일 때 현재 RFQ 에서 가져오는 검색 조각 수
    default_scope: str = "rfq"       # RFQ 를 골랐는데 범위를 안 준 요청의 범위(RFQ 가 없으면 언제나 history)
    max_sentences: int = 10           # 단일 출처에서 우선 고르는 문장 수
    mixed_seats: int = 18            # 혼합 질문에서 두 출처가 나누는 문장 수
    budget_chars: int = 1920         # 이웃 문장·표 행을 포함한 질문당 근거 입력 글자 예산
    selector: str = "rerank12"
    mixed_queries: str = "decompose"

    def check(self) -> QaSettings:
        self.history.check("history")
        self.rfq.check("rfq")
        if not 1 <= self.both_history_top_k <= 50 or not 1 <= self.both_rfq_top_k <= 50:
            raise ValueError("both_history_top_k · both_rfq_top_k 는 1 ~ 50 이어야 합니다.")
        if self.default_scope not in SCOPES:
            raise ValueError(f"default_scope 는 {', '.join(SCOPES)} 가운데 하나여야 합니다.")
        if not 2 <= self.max_sentences <= 60:
            raise ValueError("max_sentences 는 2 ~ 60 이어야 합니다.")
        if not 2 <= self.mixed_seats <= 60 or not 240 <= self.budget_chars <= 20000:
            raise ValueError("mixed_seats 는 2 ~ 60, budget_chars 는 240 ~ 20000 이어야 합니다.")
        if self.selector not in {"rerank12", "fusion", "lexical"}:
            raise ValueError("selector 는 rerank12, fusion, lexical 가운데 하나여야 합니다.")
        if self.mixed_queries not in {"single", "decompose"}:
            raise ValueError("mixed_queries 는 single 또는 decompose 여야 합니다.")
        return self

    def describe(self) -> dict:
        return {"history": asdict(self.history), "rfq": asdict(self.rfq),
                "both": {"history_top_k": self.both_history_top_k, "rfq_top_k": self.both_rfq_top_k},
                "default_scope": self.default_scope, "max_sentences": self.max_sentences, "mixed_seats": self.mixed_seats,
                "budget_chars": self.budget_chars, "selector": self.selector, "mixed_queries": self.mixed_queries}


_TOP = {"both_history_top_k": int, "both_rfq_top_k": int, "default_scope": str, "max_sentences": int,
        "mixed_seats": int, "budget_chars": int, "selector": str, "mixed_queries": str}
_PARAM = {f.name: f.type for f in fields(RetrieverParams)}


def _cast(name: str, value, kind) -> object:
    kind = {"int": int, "float": float, "bool": bool, "str": str}.get(kind, kind)
    if kind is bool:
        if isinstance(value, bool):
            return value
        if str(value).strip().lower() in {"1", "true", "yes", "on"}:
            return True
        if str(value).strip().lower() in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"{name} 는 true · false 여야 합니다.")
    if isinstance(value, bool):
        raise ValueError(f"{name} 의 값 꼴이 맞지 않습니다.")
    try:
        return kind(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 의 값 꼴이 맞지 않습니다.") from None


def merge(settings: QaSettings, values: Mapping | None, *, source: str = "설정") -> QaSettings:
    """{"history": {...}, "rfq": {...}, "both": {"history_top_k", "rfq_top_k"}, "default_scope", "max_sentences"} 를 덮어쓴다."""
    if not values:
        return settings
    if not isinstance(values, Mapping):
        raise ValueError(f"{source}은 JSON 객체여야 합니다.")
    changes: dict = {}
    for key, value in values.items():
        if key in ("history", "rfq"):
            if not isinstance(value, Mapping) or set(value) - set(_PARAM):
                raise ValueError(f"{source}의 {key} 에 모르는 이름이 있습니다.")
            current = getattr(settings, key)
            changes[key] = replace(current, **{k: _cast(f"{key}.{k}", v, _PARAM[k]) for k, v in value.items()})
        elif key == "both":
            if not isinstance(value, Mapping) or set(value) - {"history_top_k", "rfq_top_k"}:
                raise ValueError(f"{source}의 both 에 모르는 이름이 있습니다.")
            changes.update({f"both_{k}": _cast(f"both.{k}", v, int) for k, v in value.items()})
        elif key in _TOP:
            changes[key] = _cast(key, value, _TOP[key])
        elif not key.startswith("_"):          # "_doc" 같은 설명 칸은 읽지 않는다
            raise ValueError(f"{source}에 모르는 이름이 있습니다: {key}")
    return replace(settings, **changes).check()


def _config_path(env: Mapping[str, str]) -> Path | None:
    named = env.get("OPTIDOCU_QA_RETRIEVAL_CONFIG")
    if named:
        return Path(named)
    root = env.get("OPTIDOCU_REPOSITORY_ROOT")
    path = (Path(root) if root else Path(__file__).resolve().parents[3]) / "configs/b-pipeline/retrieval.json"
    return path if path.is_file() else None


def load_settings(env: Mapping[str, str] | None = None) -> QaSettings:
    """기본값 → 설정 파일 → 환경 변수. 잘못된 값은 ValueError(어느 이름인지 밝힌다)."""
    env = os.environ if env is None else env
    settings = QaSettings()
    path = _config_path(env)
    if path is not None:
        try:
            values = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raise ValueError(f"질의응답 검색 설정 파일을 읽을 수 없습니다: {path.name}") from None
        settings = merge(settings, values, source=f"설정 파일({path.name})")
    overrides: dict = {}
    for section in ("history", "rfq"):
        for name in _PARAM:
            value = env.get(f"OPTIDOCU_QA_{section.upper()}_{name.upper()}")
            if value not in (None, ""):
                overrides.setdefault(section, {})[name] = value
    for name in ("history_top_k", "rfq_top_k"):
        value = env.get(f"OPTIDOCU_QA_BOTH_{name.upper()}")
        if value not in (None, ""):
            overrides.setdefault("both", {})[name] = value
    for name in ("default_scope", "max_sentences", "mixed_seats", "budget_chars", "selector", "mixed_queries"):
        value = env.get(f"OPTIDOCU_QA_{name.upper()}")
        if value not in (None, ""):
            overrides[name] = value.strip().lower() if name == "default_scope" else value
    return merge(settings, overrides, source="환경 변수").check()
