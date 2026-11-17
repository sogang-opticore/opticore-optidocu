"""OptiDocu 공통 구조(contracts) — 단계 사이를 오가는 데이터의 한 벌과 형식 검사(WBS 1.1.1 · 판 0.2).

- 문서 · 조각 묶음(documents.ChunkSet) — 1.1.2 문서 처리의 결과
- 요구사항 · 근거 · 초안 · 점검 결과를 묶은 패킷 단위 결과(results.PacketResult) — 1.1.4 · 1.1.5 · 1.3.x · 평가
- 형식 검사 `python -m optidocu.contracts validate <파일…>` · JSON Schema `python -m optidocu.contracts schema`

칸 · 근거 · 판 바꾸는 절차는 이 폴더의 README.md 다.
"""

from optidocu.contracts.checks import CheckResult, EvidenceCheck, Finding
from optidocu.contracts.common import CONTRACT_VERSION
from optidocu.contracts.documents import (
    Chunk,
    ChunkSet,
    Diagnostic,
    DocRef,
    DocumentMeta,
    LineSpan,
    LoadFailure,
    SkippedDocument,
)
from optidocu.contracts.drafts import Calculation, Claim, Draft, FunctionReply, OpenItem, Provenance, Question
from optidocu.contracts.evidence import Evidence, SourceSpan
from optidocu.contracts.requirements import Requirement
from optidocu.contracts.results import PacketResult

__all__ = [
    "CONTRACT_VERSION",
    "DocRef", "LineSpan", "DocumentMeta", "Chunk", "LoadFailure", "SkippedDocument", "Diagnostic", "ChunkSet",
    "SourceSpan", "Evidence", "Requirement",
    "Calculation", "Claim", "Question", "FunctionReply", "OpenItem", "Provenance", "Draft",
    "Finding", "EvidenceCheck", "CheckResult", "PacketResult",
]
