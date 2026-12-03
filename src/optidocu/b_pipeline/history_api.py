"""과거 업무 이력 열람 HTTP — GET /api/v1/history/records · /api/v1/history/cases/{case_id} · /api/v1/history/document.

질의응답(B)이 근거로 쓰는 것과 같은 이력 색인(HistoryIndex)을 **읽기만** 한다. 모델 · 임베딩을 부르지 않는다. 화면의
「과거 이력」(목록 · 필터 · 한 건 열기)과 챗봇의 원문 칸(과거 문서 전체)이 쓴다.

- 권한은 질의응답과 같다(Bearer + 담당자 키 X-A-Actor-Key · 조직 설정). 그 회사 · 사업부의 주관 담당이나 부서 담당만 본다.
- 보이는 범위도 질의응답과 같다 — 기준 시각(as_of, 비우면 지금)에 열람 가능했던 기록, 사내 문서는 그때 효력이 있던 판만.
- 사례의 고객 · 품번 · 접수일 · 기간 · 부서는 등록 문서에서 만든 사례 메타데이터(b_pipeline.case_routing.metadata)다 —
  사례 고르기 · 사례 목록 질문과 같은 값이다. 평가용 자료(E 사례 · 참고답안)는 색인에 없으므로 여기에도 없다.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import PurePosixPath

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict

from optidocu.a_pipeline import api as a_api
from optidocu.a_pipeline.history import HistoryIndex
from optidocu.b_pipeline.answer import KIND_LABEL
from optidocu.b_pipeline.case_routing import metadata
from optidocu.b_pipeline.retrievers import physical
from optidocu.backend.schemas import ErrorEnvelope
from optidocu.backend.service import ServiceError


class View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HistoryPart(View):
    part: str
    revision: str            # 판 — 문서에 없으면 빈 글


class HistoryDocumentRef(View):
    doc_id: str
    revision: str
    kind: str                # assignment · historical_reply · company_document
    kind_label: str
    title: str
    department: str
    date: str                # 문서 머리말의 작성 · 발행일(YYYY-MM-DD), 없으면 열람 가능해진 날
    pieces: int              # 등록 조각 수(문단 · 목록 항목 · 표 행)


class HistoryCase(View):
    case_id: str
    request: str             # 사례를 대표하는 고객 요청번호 — 없으면 빈 글
    customer: str            # 요청번호의 고객 부호(REQ-B-… → B) — 없으면 빈 글
    parts: list[HistoryPart]        # 대표 품번과 판
    programs: list[str]
    drawings: list[str]
    received_on: str         # 접수일 — 접수 문서가 등록돼 있을 때만
    period_from: str         # 등록 문서의 첫 날 ~ 마지막 날
    period_to: str
    departments: list[str]
    topics: list[str]
    documents: list[HistoryDocumentRef]


class HistoryCompanyDocument(HistoryDocumentRef):
    scope_kind: str          # company_wide · specific · unspecified
    target: str
    effective_from: str | None
    effective_until: str | None


class HistoryRecords(View):
    company: str
    division: str
    as_of: str
    cases: list[HistoryCase]
    documents: list[HistoryCompanyDocument]


class HistoryPiece(View):
    evidence_id: str         # 질의응답 인용(citations[].evidence_id)과 같은 값 — 화면이 그 조각을 짚는다
    section: str
    place: str               # 원문 위치(줄 · 쪽 · 셀)
    piece: str               # paragraph · list_item · table_row
    text: str


class HistoryDocument(HistoryCompanyDocument):
    case_id: str
    source_name: str         # 등록한 원문 파일 이름(경로는 내보내지 않는다)
    available_at: str
    texts: list[HistoryPiece]       # 문서 차례 그대로의 본문


class HistoryCaseDetail(View):
    case: HistoryCase
    documents: list[HistoryDocument]


def _day(record: dict) -> str:
    return str(record.get("issued") or record.get("available_at") or "")[:10]


def _documents(records: list[dict]) -> list[dict]:
    """등록 조각을 문서(사례 · 문서 · 개정)마다 등록 차례 그대로 묶는다."""
    documents: dict[tuple[str, str, str], dict] = {}
    for record in records:
        title, _, section = str(record.get("title") or "").partition(" / ")
        key = (record.get("case_id") or "", record["doc_id"], record["revision"])
        document = documents.setdefault(key, {
            "case_id": key[0], "doc_id": key[1], "revision": key[2], "kind": record["kind"],
            "kind_label": KIND_LABEL.get(record["kind"], record["kind"]), "title": title or record["doc_id"],
            "department": record.get("department") or "", "date": _day(record),
            "scope_kind": record.get("scope_kind") or "unspecified", "target": record.get("target") or "",
            "effective_from": record.get("effective_from"), "effective_until": record.get("effective_until"),
            "source_name": PurePosixPath(str(record.get("source") or "")).name,
            "available_at": str(record.get("available_at") or ""), "texts": []})
        document["texts"].append({"evidence_id": record["evidence_id"], "section": section,
                                  "place": physical(str(record.get("locator") or "")),
                                  "piece": record.get("piece") or "paragraph", "text": record["text"]})
    return [{**document, "pieces": len(document["texts"])} for document in documents.values()]


def _ref(document: dict, model: type[View]) -> dict:
    return {name: document[name] for name in model.model_fields}


def _summary(meta: dict, documents: list[dict]) -> dict:
    return {"case_id": meta["case"], "request": meta["request"], "customer": meta["customer"],
            "parts": [{"part": part, "revision": revision} for part, revision in sorted(meta["main_parts"])],
            "programs": meta["programs"], "drawings": meta["drawings"], "received_on": meta["intake"],
            "period_from": meta["period"][0], "period_to": meta["period"][1], "departments": meta["departments"],
            "topics": list(meta["topics"]), "documents": [_ref(d, HistoryDocumentRef) for d in documents]}


def make_router(auth):
    errors = {401: "Bearer or actor authentication required", 403: "Actor outside the company scope",
              404: "Past case or document not found", 422: "Invalid query", 500: "Storage or internal error",
              503: "Actor directory unavailable"}
    router = APIRouter(prefix="/api/v1/history", dependencies=auth,
                       responses={k: {"model": ErrorEnvelope, "description": v} for k, v in errors.items()})

    def scope_of(company: str, division: str, identity) -> None:
        config, actor = identity
        owner, mine = a_api._access(a_api._scope(config, company, division), actor)
        a_api._allowed(owner or bool(mine))

    def index_of(request: Request) -> HistoryIndex:
        return HistoryIndex(request.app.state.backend.settings.storage_root / "a-history.sqlite3")

    def cases_of(index: HistoryIndex, company: str, division: str, instant: datetime, only: tuple[str, ...] = ()):
        """(사례 메타데이터, 사례마다 문서). 메타데이터는 사례 고르기와 같은 재료(case_documents)로 만든다."""
        material = index.case_documents(company, division, as_of=instant)
        metas = metadata({case: docs for case, docs in material.items() if not only or case in only},
                         index.case_requests(company, division, as_of=instant))
        records = index.records(company, division, as_of=instant, kinds=("assignment", "historical_reply"), cases=only)
        by_case: dict[str, list[dict]] = {}
        for document in _documents(records):
            by_case.setdefault(document["case_id"], []).append(document)
        return metas, by_case

    @router.get("/records", response_model=HistoryRecords)
    def records(request: Request, company: str = Query(min_length=1), division: str = Query(min_length=1),
                as_of: AwareDatetime | None = None, identity=Depends(a_api.identity)):
        """과거 이력 전체 목록 — 과거 사례(고객 · 품번 · 접수일 · 부서 · 문서)와 사내 문서. 본문은 싣지 않는다."""
        scope_of(company, division, identity)
        instant = as_of or datetime.now(timezone.utc)
        index = index_of(request)
        metas, by_case = cases_of(index, company, division, instant)
        company_documents = _documents(index.records(company, division, as_of=instant, kinds=("company_document",)))
        return {"company": company, "division": division, "as_of": instant.astimezone(timezone.utc).isoformat(),
                "cases": [_summary(meta, by_case.get(case, [])) for case, meta in sorted(metas.items())],
                "documents": sorted((_ref(d, HistoryCompanyDocument) for d in company_documents),
                                    key=lambda d: (d["date"], d["doc_id"]), reverse=True)}

    @router.get("/cases/{case_id}", response_model=HistoryCaseDetail)
    def case(case_id: str, request: Request, company: str = Query(min_length=1), division: str = Query(min_length=1),
             as_of: AwareDatetime | None = None, identity=Depends(a_api.identity)):
        """과거 사례 한 건 — 메타데이터와 그 사례의 문서 전체(본문은 문서 차례 그대로)."""
        scope_of(company, division, identity)
        instant = as_of or datetime.now(timezone.utc)
        metas, by_case = cases_of(index_of(request), company, division, instant, only=(case_id,))
        if case_id not in metas:
            raise ServiceError("history_not_found", "등록된 과거 사례가 아닙니다.", 404)
        documents = by_case.get(case_id, [])
        return {"case": _summary(metas[case_id], documents), "documents": [_ref(d, HistoryDocument) for d in documents]}

    @router.get("/document", response_model=HistoryDocument)
    def document(request: Request, company: str = Query(min_length=1), division: str = Query(min_length=1),
                 doc_id: str = Query(min_length=1), revision: str = "", case_id: str = "",
                 as_of: AwareDatetime | None = None, identity=Depends(a_api.identity)):
        """등록 문서 한 건의 본문 전체 — 사내 문서, 또는 사례(case_id)의 문서. revision 을 비우면 그 문서의 마지막 등록 판."""
        scope_of(company, division, identity)
        instant = as_of or datetime.now(timezone.utc)
        index = index_of(request)
        records = (index.records(company, division, as_of=instant, kinds=("assignment", "historical_reply"), cases=(case_id,))
                   if case_id else index.records(company, division, as_of=instant, kinds=("company_document",)))
        found = [d for d in _documents(records) if d["doc_id"] == doc_id and (not revision or d["revision"] == revision)]
        if not found:
            raise ServiceError("history_not_found", "등록된 과거 문서가 아닙니다.", 404)
        return _ref(found[-1], HistoryDocument)

    return router
