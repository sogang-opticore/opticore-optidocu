"""검색기 둘 — 과거 업무 이력 검색기와 현재 RFQ 검색기(1.2.2).

두 자료는 글의 꼴과 분포가 다르다(이력 = 회신 · 배정 · 사내 기준, RFQ = 고객이 보낸 요청서 · 표 · 도면 글자). 한 풀에 섞어
유사한 조각 몇 개를 뽑으면 한쪽이 다른 쪽을 밀어낸다. 그래서 풀 · 파라미터 · 순위를 따로 두고, 범위가 both 여도 각자
뽑은 뒤에 출처를 붙여 넘긴다. 순위는 둘 다 E5(의미) + BM25(낱말) + 번호의 결합 순위(RRF)다.

검색 결과(hit) 하나 = 검색 조각 하나. `members` 에 그 검색 조각을 이루는 등록 조각이 원문 위치와 함께 들어 있다.
"""
from __future__ import annotations

import json
import re

from optidocu.a_pipeline.export import _location
from optidocu.a_pipeline.retrieval import bm25_scores, fusion, identifiers, terms
from optidocu.b_pipeline.case_routing import eligible, metadata, route
from optidocu.b_pipeline.chunking import window_text, windows
from optidocu.b_pipeline.settings import RetrieverParams
from optidocu.b_pipeline.vectors import VectorCache
from optidocu.ingestion.header import parse_header

_LINE = re.compile(r"^L(\d+)")


def physical(locator: str) -> str:
    """색인의 locator(「L3-L5 [{...}]」 꼴)를 사람이 읽는 위치로."""
    head, _, tail = locator.partition(" ")
    places = []
    if tail.startswith("["):
        try:
            places = [_location({"origins": json.loads(tail)})]
        except ValueError:
            places = []
    return " · ".join(p for p in [head, *places] if p)


def _rank(query: str, passages: list[str], vectors: list, query_vector: list, codes: list[str], params: RetrieverParams,
          lexical: set[str] | None, *, rare_ratio: float) -> list[dict]:
    """결합 순위 차례로 (조각 번호 · 의미 유사도 · BM25 · 겹친 낱말 · 드문 낱말 · 번호 일치)."""
    import numpy as np

    matrix = np.asarray(vectors, dtype=np.float32)
    similarities = (matrix @ np.asarray(query_vector, dtype=np.float32)).tolist()
    extra = {"codes": list(codes)} if codes else {}
    order = fusion(query, passages, similarities, rrf_k=params.rrf_k, weights=params.weights, **extra)
    query_terms = set(lexical) if lexical is not None else {t for t in terms(query) if len(t) > 2}
    sparse = bm25_scores(query, passages)
    passage_terms = [set(terms(p)) for p in passages]
    frequency: dict[str, int] = {}
    for found in passage_terms:
        for term in query_terms & found:
            frequency[term] = frequency.get(term, 0) + 1
    rare = {t for t, n in frequency.items() if n <= max(3, rare_ratio * len(passages))}
    # 번호(품번 · 요청번호)와 그 토막이 아닌 질문 낱말 — 번호만 겹친 조각을 가려내는 데 쓴다
    plain = {t for t in query_terms if not any(t in code or code in t for code in codes)}
    ranked = []
    for rank, index in enumerate(order, 1):
        lowered = passages[index].casefold()
        ranked.append({"index": index, "rank": rank, "similarity": round(similarities[index], 4),
                       "bm25": round(sparse[index], 3), "lexical": len(query_terms & passage_terms[index]),
                       "salient": sorted(rare & passage_terms[index]),
                       "plain": len(plain & passage_terms[index]),
                       "code_match": [c for c in codes if c in lowered]})
    return ranked


def _take(ranked: list[dict], pool: list[dict], limit: int, per_document: int) -> list[dict]:
    hits, count = [], {}
    for row in ranked:
        window = pool[row["index"]]
        if per_document and count.get(window["document"], 0) >= per_document:
            continue
        count[window["document"]] = count.get(window["document"], 0) + 1
        hits.append({**window, **{k: v for k, v in row.items() if k != "index"}})
        if len(hits) == limit:
            break
    return hits


# ── 과거 업무 이력 ────────────────────────────────────────────────────────────────────────────────

def _history_window(members: list[dict]) -> dict:
    first = members[0]
    text = "\n".join(m["text"] for m in members)
    return {**{k: v for k, v in first.items() if k != "members"}, "text": text, "members": members,
            "document": (first.get("case_id", ""), first.get("doc_id", ""), first.get("revision", ""), first.get("source", "")),
            "passage": "\n".join(filter(None, [first.get("title", ""), first.get("department", ""),
                                               first.get("target", ""), text]))}


def search_history(index, company: str, division: str, query: str, *, as_of, params: RetrieverParams, limit: int,
                   codes: list[str] | tuple = (), department: str | None = None, lexical: set[str] | None = None,
                   cache: VectorCache | None = None, mixed: bool = False, content_route: bool = True) -> list[dict]:
    """과거 배정 · 과거 회신 · 사내 문서에서 검색 조각 limit 개. 기준 시각에 열람 가능했고 효력이 있던 것만.

    질문이 과거 사례를 직접 부르면(사례 번호 · 그 사례에만 나오는 요청번호), 또는 번호 없이 묘사한 사례를 메타데이터 정렬로
    확실히 고르면(case_routing, 그 조각에는 `case_routed`) 그 사례의 기록 안에서 먼저 찾고, 모자라는
    자리만 전체 순위로 채운다. 사례의 조각에는 사례 번호가 글로 적혀 있지 않아, 이렇게 하지 않으면 「H07 에서는 어떻게
    했나」가 다른 사례의 비슷한 글로 간다. 그 사례에서 찾은 검색 조각에는 `case_focus` 에 사례 번호가 남는다.
    번호로 부르지 않은 질문이 품번을 대면(「4월 22일 B-EM110 건」) 그 품번을 다루지 않은 사례의 기록은 쓰지 않는다 —
    날짜 · 낱말만 같은 다른 품번 사례의 기록으로 그 품번의 이력을 답하지 않게.
    """
    named = tuple(index.named_cases(company, division, query, as_of=as_of)) if params.case_focus else ()
    routed, allowed = False, None
    if not named and params.case_focus and params.case_route and hasattr(index, "case_documents"):
        # 번호 없이 사례를 묘사한 질문(「3월에 접수한 B-MP120 A 1,502개 건」) — 사례 메타데이터로 정렬해 확실할 때만 고른다
        documents = index.case_documents(company, division, as_of=as_of)
        metas = metadata(documents)
        picked = route(query, documents, mixed=mixed, content=content_route, metas=metas)
        named, routed = ((picked,), True) if picked else ((), False)
        # 질문이 댄 품번을 다루지 않은 사례의 기록은 근거로 쓰지 않는다(사례 밖 기록 · 사내 문서는 그대로)
        allowed = eligible(query, metas, mixed=mixed)
    if not named:
        return _search_history(index, company, division, query, as_of=as_of, params=params, limit=limit, codes=codes,
                               department=department, lexical=lexical, cache=cache, allowed=allowed)
    focused = _search_history(index, company, division, query, as_of=as_of, params=params, limit=limit, codes=codes,
                              department=department, lexical=lexical, cache=cache, cases=named)
    hits = [{**hit, "case_focus": hit.get("case_id", ""), **({"case_routed": True} if routed else {})} for hit in focused]
    if len(hits) < limit:
        seen = {tuple(m["evidence_id"] for m in hit["members"]) for hit in hits}
        for hit in _search_history(index, company, division, query, as_of=as_of, params=params, limit=limit + len(hits),
                                   codes=codes, department=department, lexical=lexical, cache=cache, allowed=allowed):
            if len(hits) < limit and tuple(m["evidence_id"] for m in hit["members"]) not in seen:
                hits.append(hit)
    return hits


def _search_history(index, company: str, division: str, query: str, *, as_of, params: RetrieverParams, limit: int,
                    codes, department, lexical, cache, cases: tuple[str, ...] = (),
                    allowed: set[str] | None = None) -> list[dict]:
    """allowed 를 주면 사례 기록은 그 사례들 것만 쓴다(사례 밖 기록은 그대로)."""
    def keep(row):
        return allowed is None or not row.get("case_id") or row["case_id"] in allowed
    if not params.regrouped:
        # 등록 조각 그대로 — A 파이프라인과 같은 색인 · 같은 벡터를 쓴다(다시 임베딩하지 않는다).
        hits = index.passages(company, division, query, as_of=as_of, limit=limit if allowed is None else limit * 4,
                              codes=codes, department=department, lexical_terms=lexical, per_document=params.per_document,
                              rrf_k=params.rrf_k, weights=params.weights, cases=cases)
        return [{**hit, "origin": "history", "members": [{**hit, "origin": "history"}]} for hit in hits if keep(hit)][:limit]
    records = [r for r in index.records(company, division, as_of=as_of, department=department, cases=cases) if keep(r)]
    if not records:
        return []
    documents: dict[tuple, list[dict]] = {}
    for record in records:
        key = (record.get("case_id", ""), record["doc_id"], record["revision"], record.get("source", ""))
        documents.setdefault(key, []).append({**record, "origin": "history"})
    pool = []
    for rows in documents.values():
        rows.sort(key=lambda r: int(m.group(1)) if (m := _LINE.match(r.get("locator", ""))) else 10 ** 9)
        pieces = [{"text": r["text"], "kind": r.get("piece") or "paragraph", "section": r.get("title", ""),
                   "table_header": None} for r in rows]
        for members in windows(pieces, size=params.chunk_size, overlap=params.chunk_overlap,
                               table_atomic=params.table_atomic, table_max=params.table_max_chars):
            pool.append(_history_window([rows[i] for i in members]))
    cache = cache or VectorCache(None, index._model())
    vectors, _ = cache.encode([w["passage"] for w in pool])
    query_vector, = index._model().encode([query], query=True)
    ranked = _rank(query, [w["passage"] for w in pool], vectors, query_vector, list(codes), params, lexical,
                   rare_ratio=0.2)
    return _take(ranked, pool, limit, params.per_document)


# ── 현재 RFQ ──────────────────────────────────────────────────────────────────────────────────────

def citation_sources(view: dict) -> list[dict]:
    """원문 조각을 읽을 수 없을 때 쓰는 대신 — 이번 RFQ 의 고객 요구에 달린 원문 인용(담당자에게 보이는 범위)."""
    rows = []
    for requirement in view.get("requirements", []):
        for i, citation in enumerate(requirement.get("citations", [])):
            if not (citation.get("quote") or "").strip():
                continue
            rows.append({"chunk_id": citation.get("chunk_id") or f"{requirement['requirement_id']}-{i}",
                         "document_id": citation.get("document_id") or citation.get("filename") or "rfq",
                         "filename": citation.get("filename", ""), "text": citation["quote"],
                         "origins": citation.get("origins") or [], "kind": "paragraph",
                         "section": [f"고객 요구 {requirement['requirement_id']}"], "table_header": None})
    return rows


def rfq_pieces(sources: list[dict], as_of: str = "") -> dict[str, list[dict]]:
    """RFQ 원문 조각(sources.collect 꼴)을 문서마다 문서 차례로 — 근거 문장이 될 조각(passage) 꼴로 바꾼다."""
    documents: dict[str, list[dict]] = {}
    seen = set()
    for source in sources:
        text = (source.get("text") or "").strip()
        if not text or source["chunk_id"] in seen:
            continue
        seen.add(source["chunk_id"])
        section = [s for s in (source.get("section") or []) if s]
        chunk_id = str(source["chunk_id"])
        part = "header" if chunk_id.endswith("#header") else "drawing" if "#svg-" in chunk_id else "body"
        place = _location({"origins": source.get("origins") or []}) or str(source.get("locator") or "")
        if isinstance(source.get("locator"), dict):          # 공통 구조의 줄 범위 {"kind": "lines", "start", "end"}
            span = source["locator"]
            place = place or (f"L{span.get('start')}" if span.get("start") == span.get("end")
                              else f"L{span.get('start')}-L{span.get('end')}")
        filename = source.get("filename", "")
        documents.setdefault(str(source["document_id"]), []).append({
            "kind": "current_rfq", "origin": "current_rfq", "evidence_id": f"RFQ:{chunk_id}", "chunk_id": chunk_id,
            "document_id": str(source["document_id"]), "filename": filename, "doc_id": filename, "revision": "",
            "case_id": "", "department": "", "title": " / ".join([filename, *section]) if filename else " / ".join(section),
            "locator": place, "place": place, "origins": source.get("origins") or [], "text": text,
            "available_at": as_of, "part": part, "piece": source.get("kind") or "paragraph", "section": section,
            "table_header": source.get("table_header"), "is_drawing": bool(source.get("is_drawing"))})
    ordered: dict[str, list[dict]] = {}
    for d_index, (document, rows) in enumerate(documents.items()):
        rows.sort(key=lambda r: 0 if r["part"] == "header" else 1)          # 머리말을 그 문서의 맨 앞에(나머지는 문서 차례 그대로)
        for p_index, row in enumerate(rows):
            row["order"] = (d_index, p_index)
        ordered[document] = rows
    return ordered


def rfq_codes(sources: list[dict], limit: int = 6) -> list[str]:
    """이번 RFQ 의 품번 · 도면 · 규격 번호(자주 나오는 차례) — both 범위에서 같은 품목의 과거 이력을 찾는 데 쓴다."""
    return identifiers("\n".join(s.get("text") or "" for s in sources), limit=limit)


def _rfq_window(rows: list[dict]) -> dict:
    first = rows[0]
    text = "\n".join(r["text"] for r in rows)
    places = list(dict.fromkeys(r["place"] for r in rows if r["place"]))
    place = places[0] if len(places) == 1 else f"{places[0]} ~ {places[-1]}" if places else ""
    return {"kind": "current_rfq", "origin": "current_rfq", "evidence_id": first["evidence_id"], "doc_id": first["doc_id"],
            "revision": "", "case_id": "", "department": "", "title": first["title"], "filename": first["filename"],
            "document_id": first["document_id"], "place": place, "locator": place, "text": text, "members": rows,
            "available_at": first["available_at"], "document": first["document_id"], "order": first["order"],
            "passage": "\n".join(filter(None, [first["title"], text]))}


def rfq_pool(sources: list[dict], params: RetrieverParams, as_of: str = "") -> list[dict]:
    pool = []
    for rows in rfq_pieces(sources, as_of).values():
        pieces = [{"text": r["text"], "kind": r["piece"], "section": (r["part"], *r["section"]),
                   "table_header": tuple(r["table_header"]) if r["table_header"] else None} for r in rows]
        for members in windows(pieces, size=params.chunk_size, overlap=params.chunk_overlap,
                               table_atomic=params.table_atomic, table_max=params.table_max_chars):
            pool.append(_rfq_window([rows[i] for i in members]))
    return pool


def search_rfq(sources: list[dict], query: str, *, embedder, params: RetrieverParams, limit: int,
               codes: list[str] | tuple = (), lexical: set[str] | None = None, cache: VectorCache | None = None,
               as_of: str = "") -> list[dict]:
    """현재 RFQ 원문에서 검색 조각 limit 개. 이 RFQ 안에서만 찾는다."""
    pool = rfq_pool(sources, params, as_of)
    if not pool:
        return []
    cache = cache or VectorCache(None, embedder)
    vectors, _ = cache.encode([w["passage"] for w in pool])
    query_vector, = embedder.encode([query], query=True)
    # 한 RFQ 안에서는 여러 조각에 나오는 낱말(품번 · 「납기」)도 질문의 닻이다 — 드문 낱말로 좁히지 않는다.
    ranked = _rank(query, [w["passage"] for w in pool], vectors, query_vector, list(codes), params, lexical,
                   rare_ratio=1.0)
    # 문서 머리말(제목 · 문서번호 · 요청번호 · 대상 · 발행 줄)은 그 RFQ 의 문서마다 거의 같은 글이 되풀이되고, 짧아서 어느
    # 질문과도 비슷하게 나온다. 그대로 두면 머리말 여러 개가 본문 조각의 자리를 차지한다 — header_chunks 개까지만 고른다.
    kept, headers = [], 0
    for row in ranked:
        if pool[row["index"]]["members"][0]["part"] == "header":
            headers += 1
            if headers > params.header_chunks:
                continue
        kept.append(row)
    return _take(kept, pool, limit, params.per_document)


def upload_sources(loaded: list, originals: dict[str, bytes] | None = None) -> list[dict]:
    """접수 파일을 읽은 결과(ingestion.upload.LoadedUpload 목록)를 원문 조각으로 — 백엔드 없이(sources.collect 와 같은 칸).

    평가 · 시험에서 RFQ 파일을 바로 검색 대상으로 쓸 때 쓴다. 서버에서는 `a_pipeline.sources.collect` 가 같은 일을 한다.
    originals(문서 ID → 원문 바이트)를 주면 서버처럼 Markdown 문서의 머리말(제목 · 문서번호 · 요청번호 · 대상 줄)도
    `#header` 조각으로 넣는다.
    """
    rows = []
    for item in loaded:
        content = (originals or {}).get(item.document_id)
        if content is not None and item.filename.lower().endswith((".md", ".markdown")) and (item.header or item.title):
            lines = content.decode("utf-8-sig").splitlines()
            end = parse_header(lines).end_line or 1
            rows.append({"chunk_id": f"{item.document_id}#header", "document_id": item.document_id,
                         "filename": item.filename, "text": "\n".join(lines[:end]), "locator": f"L1-L{end}",
                         "origins": [{"kind": "lines", "lines": f"L1-L{end}"}], "section": [], "table_header": None,
                         "kind": "paragraph"})
        for located in item.located:
            chunk = located.chunk
            origins = [{k: list(v) if k == "bbox" else v for k, v in vars(o).items() if v is not None}
                       for o in located.origins]
            rows.append({"chunk_id": chunk.chunk_id, "document_id": item.document_id, "filename": item.filename,
                         "text": chunk.text, "origins": origins, "locator": str(chunk.locator),
                         "section": list(chunk.section), "table_header": chunk.table_header, "kind": chunk.kind})
    return rows
