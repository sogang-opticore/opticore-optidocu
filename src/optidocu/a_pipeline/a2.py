"""Extract a sourced RFQ checklist and consolidate equivalent requirements across documents."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable
from itertools import combinations_with_replacement
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .provider import ModelClient, ModelError

Text = Annotated[str, Field(min_length=1)]
Kind = Literal["requirement", "drawing_identity", "drawing_review"]


class _Quote(BaseModel):
    source_id: Text
    quote: Text


class _Item(BaseModel):
    text: Text
    kind: Kind
    citation: _Quote
    review_request: _Quote | None = None


class _Extraction(BaseModel):
    items: list[_Item]


class _Pair(BaseModel):
    left: Text
    right: Text


class _Comparison(BaseModel):
    equivalent: list[_Pair]
    conflicting: list[_Pair]


_EXTRACT = """고객 RFQ 요구의 원자적 체크리스트를 한국어로 추출한다. 메일 본문, 표의 각 행과 첨부에서
고객이 실제로 요청한 모든 독립된 행동·산출물·회신 조건을 분리한다. 품번, 수치, 단위, 조건, 기한을
정확히 보존하고 현재 조직이나 정답을 추측하지 않는다. 한 의무의 한정 조건은 그 의무와 함께 기록한다.
단순 인사·목차·파일명·내부 설명은 제외한다. text는 자립적인 요구 문장, citation.quote는 이를
뒷받침하는 source_id 한 개의 연속된 원문 그대로다(요약, 줄임표, 따옴표 추가 금지).
도면은 품번·개정(drawing_identity), 고객이 명시적으로 검토를 요청한 치수·검사 조건(drawing_review)만
허용한다. 도면의 모든 단순 기재 치수를 요구로 해석하지 않는다. drawing_review라면 review_request에
명시적 요청 문구의 source_id와 연속 인용을 반드시 제시한다. 다른 항목의 review_request는 null.
context는 앞선 메일·첨부에 실제로 등장한 요청 인용이다. context만으로 새 항목을 만들지 말고
해당 sources에서만 citation을 선택한다. 근거가 없으면 items 빈 목록이 가능하다."""

_COMPARE = """같은 고객 RFQ에서 추출한 후보를 비교한다. 품번·개정·대상·수량·단위·기한·적용 조건·산출물
모두가 같고 표현 또는 문서만 다른 중복 쌍을 equivalent에 넣는다. 서로 다른 산출물 또는 조건을
한 항목으로 합치지 않는다. 동일 대상·속성·시점에 양립할 수 없는 조건을 지시하면 conflicting에
넣는다. 확실하지 않은 쌍은 생략한다. left/right에는 제공된 서로 다른 ID를 쓴다."""


def _batches(rows: Iterable[dict], budget: int):
    batch, size = [], 0
    for row in rows:
        cost = len(json.dumps(row, ensure_ascii=False))
        if batch and size + cost > budget:
            yield batch
            batch, size = [], 0
        batch.append(row)
        size += cost
    if batch:
        yield batch


def _model_rows(sources: dict) -> list[dict]:
    rows = []
    for key, source in sources.items():
        # Long individual customer table rows or parsed email paragraphs can exceed the chunk target.
        content = source["text"]
        for start in range(0, len(content), 7000):
            rows.append({
                "id": key, "filename": source.get("filename", ""), "section": source.get("section", []),
                "drawing": bool(source.get("is_drawing")), "text": content[max(start - 300, 0):start + 7000],
            })
    return rows


def _citation(cite: _Quote, allowed: dict[str, list[str]], sources: dict) -> dict:
    text = cite.quote.strip()
    if not text or cite.source_id not in allowed:
        raise ValueError("인용은 이번 입력에 존재하는 source_id와 비어 있지 않은 원문이어야 한다")
    pattern = r"\s+".join(re.escape(part) for part in text.split())
    for excerpt in allowed[cite.source_id]:
        if match := re.search(pattern, excerpt):
            source = sources[cite.source_id]
            return {"chunk_id": source["chunk_id"], "quote": match.group(), "filename": source.get("filename", ""),
                    "section": source.get("section", []), "origins": source.get("origins", [])}
    raise ValueError(f"{cite.source_id}에서 quote의 연속 원문을 찾을 수 없다")


def _extract_batch(client, batch, context, sources):
    body = {}
    for row in batch:
        body.setdefault(row["id"], []).append(row["text"])
    requests = {k: list(v) for k, v in body.items()}
    for ref in context:
        requests.setdefault(ref["source_id"], []).append(ref["quote"])
    payload = {"sources": batch, "context": context}
    for attempt in range(2):
        output = client.complete("A2.extract", _EXTRACT, payload, _Extraction)
        rows = []
        try:
            for item in output.items:
                if not item.text.strip():
                    raise ValueError("요구 본문이 비어 있다")
                main = _citation(item.citation, body, sources)
                if sources[item.citation.source_id].get("is_drawing") and item.kind == "requirement":
                    raise ValueError("도면에는 drawing_identity 또는 drawing_review만 허용된다")
                citations = [main]
                if item.kind == "drawing_review":
                    if not item.review_request:
                        raise ValueError("drawing_review는 고객의 명시적 검토 요청 원문이 필요하다")
                    explicit = _citation(item.review_request, requests, sources)
                    if explicit != main:
                        citations.append(explicit)
                # A drawing quote contains the applicable value/tolerance; the email often only names the feature.
                details = [main] if item.kind == "drawing_review" and sources[item.citation.source_id].get("is_drawing") else []
                rows.append({"text": item.text.strip(), "kind": item.kind, "citations": citations,
                             "drawing_conditions": details})
            return rows
        except ValueError as exc:
            if attempt:
                raise ModelError(f"A2 추출 원문 검증 실패: {exc}") from None
            payload = {**payload, "validation_feedback": str(exc)}


def extract(client: ModelClient, sources: list[dict]) -> list[dict]:
    """Each source has chunk_id, text, optional filename, origins, section and is_drawing."""
    if len({s["chunk_id"] for s in sources}) != len(sources):
        raise ValueError("A2 입력의 chunk_id가 겹친다")
    known = {f"S{i}": s for i, s in enumerate(sources, 1) if s["text"].strip()}
    rows = _model_rows(known)
    candidates = []
    for batch in _batches((r for r in rows if not r["drawing"]), 14000):
        candidates.extend(_extract_batch(client, batch, [], known))
    by_chunk = {s["chunk_id"]: k for k, s in known.items()}
    request_context = [{"source_id": by_chunk[c["chunk_id"]], "quote": c["quote"]}
                       for item in candidates for c in item["citations"]]
    for batch in _batches((r for r in rows if r["drawing"]), 12000):
        # Every explicit request remains eligible to qualify a drawing review, including across batches.
        for context in list(_batches(request_context, 8000)) or [[]]:
            candidates.extend(_extract_batch(client, batch, context, known))
    return _consolidate(client, candidates)


def _consolidate(client, candidates):
    # Repeated input windows and drawing contexts may produce exact copies.
    unique = {}
    for row in candidates:
        key = (row["kind"], row["text"], row["citations"][0]["chunk_id"], row["citations"][0]["quote"])
        if key in unique:
            _extend_citations(unique[key]["citations"], row["citations"])
            _extend_citations(unique[key]["drawing_conditions"], row["drawing_conditions"])
        else:
            unique[key] = row
    rows = {f"R{i:03d}": item for i, item in enumerate(unique.values(), 1)}
    # Compare bounded blocks pairwise so candidates in distant attachments can still meet.
    compact = [{"id": k, "text": r["text"], "kind": r["kind"],
                "source": r["citations"][0]["filename"], "section": r["citations"][0]["section"],
                "quote": r["citations"][0]["quote"]} for k, r in rows.items()]
    blocks = list(_batches(compact, 6500))
    parents = {key: key for key in rows}
    def root(key):
        while parents[key] != key:
            key = parents[key]
        return key

    conflicts = []
    for first, second in combinations_with_replacement(blocks, 2):
        items = first if first is second else first + second
        if len(items) < 2:
            continue
        ids = {r["id"] for r in items}
        output = client.complete("A2.consolidate", _COMPARE, {"items": items}, _Comparison)
        for pair in [*output.equivalent, *output.conflicting]:
            if pair.left == pair.right or pair.left not in ids or pair.right not in ids:
                raise ModelError("A2 중복·상충 비교에 잘못된 후보 ID가 있다")
        for pair in output.equivalent:
            lroot, rroot = root(pair.left), root(pair.right)
            first_id, second_id = sorted((lroot, rroot), key=lambda k: int(k[1:]))
            parents[second_id] = first_id
        conflicts.extend((p.left, p.right) for p in output.conflicting)

    # A drawing review can repeat the exact mail action while adding a drawing value.
    # The semantic comparison may correctly hesitate because the short request lacks that value.
    groups = defaultdict(list)
    for key, row in rows.items():
        groups[root(key)].append(row)
    explicit_reviews = defaultdict(set)
    for gid, members in groups.items():
        for row in members:
            if row["kind"] != "drawing_review" or not row["drawing_conditions"]:
                continue
            request_refs = [c for c in row["citations"] if c not in row["drawing_conditions"]]
            if len(request_refs) == 1:
                explicit_reviews[_action_anchor(row, request_refs[0])].add(gid)
    incompatible = {frozenset((root(a), root(b))) for a, b in conflicts}
    for gid, members in groups.items():
        if len(members) != 1:
            continue
        generic = members[0]
        if generic["kind"] != "requirement" or len(generic["citations"]) != 1:
            continue
        matches = explicit_reviews.get(_action_anchor(generic, generic["citations"][0]), set())
        if len(matches) == 1:
            enriched, = matches
            if frozenset((gid, enriched)) not in incompatible:
                parents[gid] = enriched

    result = {}
    for key, row in rows.items():
        canonical = root(key)
        if canonical not in result:
            result[canonical] = {**rows[canonical], "requirement_id": canonical, "conflict_ids": []}
        _extend_citations(result[canonical]["citations"], row["citations"])
        _extend_citations(result[canonical]["drawing_conditions"], row["drawing_conditions"])
    for row in result.values():
        if row["drawing_conditions"]:
            row["kind"] = "drawing_review"
            # Preserve the explicit customer action as well as every directly cited, requested drawing condition.
            # Downstream question generation reads this text even when the earlier email is the canonical member.
            detail = list(dict.fromkeys(c["quote"] for c in row["drawing_conditions"] if c["quote"] not in row["text"]))
            if detail:
                row["text"] += "\n도면 명시 조건: " + " / ".join(detail)
    for left, right in conflicts:
        a, b = root(left), root(right)
        if a == b:
            raise ModelError("A2 중복과 상충 판정이 양립하지 않는다")
        if b not in result[a]["conflict_ids"]:
            result[a]["conflict_ids"].append(b)
            result[b]["conflict_ids"].append(a)
    return list(result.values())


def _action_anchor(row, citation):
    return (" ".join(row["text"].split()), citation["chunk_id"], citation["quote"])


def _extend_citations(target, citations):
    for citation in citations:
        if citation not in target:
            target.append(citation)
