"""근거답안(evaluation/<D사례>/<시점>/answer-rubric.json) → 패킷 단위 결과(PacketResult) dict — 시험 도구.

공통 구조가 데이터의 실제 답안(요구 · 주장 · 근거 · 계산 · 질의)을 칸을 잃지 않고 담는지 재려고 옮긴다. 제품 코드가 아니다.
개발용 D01–D08 만 옮긴다 — 평가용 E01–E16 은 최종 평가에 남겨 둔다(평가 계획 3절: 개발 중에 본 정답을 최종평가에 재사용하지 않는다).

옮기는 규칙(근거답안 칸 → 공통 구조 칸)
- requirement_response_links[] 하나 = 요구 하나: requirement_id · requirement_evidence → source · accepted_answer_scope → 초안 글
- 그 요구의 answer_claim_ids 가 가리키는 주장 = 초안의 claims(judgment · type · calculation · uncertainty · alternative_question 그대로)
- 주장의 evidence[] = 그 요구에 붙은 근거(같은 문서 · 줄 · 인용 글은 하나로) · 문서 칸(세계 · 효력 · 대상)은 같은 패킷의 조각 묶음에서
  (효력 판정을 적으므로 효력 기간의 뜻 effective_status 도 적는다 — 날짜가 없으면 unbounded)
- 초안의 검토 상태 = 판단불가 주장이 있으면 미확인 · 조건부 주장이 있으면 조건부 · 아니면 확인(근거답안은 요구마다 상태 낱말을 따로 적지 않는다)
- 필수 여부 = rubric[] 의 같은 요구 항목(<사례>-<시점>-<요구 ID>)의 importance
- 점검 결과 = 요구마다 근거 대조(패킷 안 · 인용 글이 원문 줄에 있는가 · 판단 시각에 효력이 있는가)
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from optidocu.contracts.common import effect_status, in_effect, requirement_id_form
from optidocu.contracts.documents import ChunkSet, LineSpan

KST_STAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+09:00$")


def rubric_path(root: Path, case: str, stage: str) -> Path:
    if not case.startswith("D"):
        raise ValueError(f"평가용 사례({case})의 근거답안은 열지 않는다 — 개발용 D 만 옮긴다")
    return Path(root) / f"datasets/automotive-rfq/evaluation/{case}/{stage}/answer-rubric.json"


def _lines(root: Path, path: str, cache: dict) -> list[str]:
    if path not in cache:
        text = (Path(root) / path).read_text(encoding="utf-8").split("\n")
        cache[path] = text[:-1] if text and text[-1] == "" else text
    return cache[path]


def convert(root: Path, case: str, stage: str, chunk_set: ChunkSet, chunk_set_sha256: str) -> dict:
    rubric = json.loads(rubric_path(root, case, stage).read_text(encoding="utf-8"))
    metas = {m.path: m for m in chunk_set.documents}
    by_doc: dict[str, list[tuple[LineSpan, str]]] = {}
    for c in chunk_set.chunks:
        by_doc.setdefault(c.doc.key, []).append((c.locator, c.chunk_id))
    claims = {c["claim_id"]: c for c in rubric["answer_claims"]}
    importance = {r["item_id"]: r["importance"] for r in rubric["rubric"]}
    as_of = chunk_set.as_of
    files: dict = {}

    def span(ev: dict) -> dict:
        meta = metas[ev["path"]]
        if (meta.doc.doc_id, meta.doc.doc_revision, meta.sha256) != (ev["doc_id"], ev["revision"], ev["sha256"]):
            raise ValueError(f"근거답안의 문서 칸이 패킷과 다르다: {ev['path']}")
        a, b = ev["line_start"], ev["line_end"]
        ids = [cid for loc, cid in by_doc.get(meta.doc.key, []) if not (loc.end < a or loc.start > b)]
        return {"doc": meta.doc.model_dump(), "path": ev["path"], "sha256": ev["sha256"],
                "locator": {"kind": "lines", "start": a, "end": b}, "literal": ev["literal"], "chunk_ids": ids}

    requirements, evidence, drafts, checks = [], [], [], []
    for link in rubric["requirement_response_links"]:
        rid, req_ev = link["requirement_id"], link["requirement_evidence"]
        requirements.append({
            "requirement_id": rid, "id_form": requirement_id_form(rid),
            "request_id": chunk_set.request_id, "request_rev": chunk_set.request_rev,
            "text": req_ev["literal"], "source": span(req_ev),
            "importance": importance.get(f"{case}-{stage}-{rid}"),
        })
        seen: dict[tuple, str] = {}
        draft_claims, ev_checks = [], []
        for cid in link["answer_claim_ids"]:
            c = claims[cid]
            ids = []
            for ev in c["evidence"]:
                key = (ev["path"], ev["line_start"], ev["line_end"], ev["literal"])
                if key not in seen:
                    meta = metas[ev["path"]]
                    eid = f"EV-{len(evidence) + 1:04d}"
                    seen[key] = eid
                    live = in_effect(as_of, meta.effective_from, meta.effective_until, meta.effective_status)
                    evidence.append({
                        "evidence_id": eid, "requirement_id": rid, "source": span(ev),
                        "effective_from": meta.effective_from.isoformat() if meta.effective_from else None,
                        "effective_until": meta.effective_until.isoformat() if meta.effective_until else None,
                        "effective_status": effect_status(meta.effective_from, meta.effective_until, meta.effective_status),
                        "target": meta.target, "in_effect": live,
                    })
                    seg = "\n".join(_lines(root, ev["path"], files)[ev["line_start"] - 1:ev["line_end"]])
                    ev_checks.append({"evidence_id": eid, "in_packet": True, "literal_matches": ev["literal"] in seg,
                                      "in_effect": live})
                ids.append(seen[key])
            draft_claims.append({
                "claim_id": cid, "judgment": c["judgment"], "type": c["type"], "evidence_ids": list(dict.fromkeys(ids)),
                "calculation": c["calculation"], "uncertainty": c["uncertainty"],
                "alternative_question": c["alternative_question"],
            })
        types = {c["type"] for c in draft_claims}
        status = "미확인" if "판단불가" in types else "조건부" if "조건부" in types else "확인"
        open_items = []
        if status == "미확인":
            for c in draft_claims:
                if c["type"] == "판단불가":
                    alt = c["alternative_question"]
                    open_items.append({"reason": c["uncertainty"] or (alt if isinstance(alt, str) else c["judgment"]),
                                       "action": alt if isinstance(alt, str) else ""})
        drafts.append({
            "requirement_id": rid, "review_status": status, "text": link["accepted_answer_scope"],
            "claims": draft_claims, "questions": _questions(rubric["questions"], {c["claim_id"] for c in draft_claims}),
            "open_items": open_items,
            "generation": {"method": "human", "settings": {"source": "answer-rubric", "case": case, "stage": stage}},
        })
        checks.append({"requirement_id": rid, "draft_status": status, "checker": {"method": "rule"},
                       "evidence_checks": ev_checks})
    return {
        "contract_version": "0.2", "contract_type": "packet_result", "dataset_version": chunk_set.dataset_version,
        "case_key": rubric["case_key"], "split": rubric["split"], "packet_id": chunk_set.packet_id,
        "packet_sha256": chunk_set.packet_sha256, "world_id": chunk_set.world_id, "request_id": chunk_set.request_id,
        "request_rev": chunk_set.request_rev, "stage": rubric["stage"], "as_of": rubric["as_of"],
        "chunk_set_sha256": chunk_set_sha256,
        "requirements": requirements, "evidence": evidence, "drafts": drafts, "checks": checks,
    }


def _questions(questions: list[dict], claim_ids: set[str]) -> list[dict]:
    """근거답안의 질의 가운데 이 초안의 주장에 이어진 것 — 질의 칸은 사례마다 이름이 달라(to · owner · related_claims · linked_claim …) 맞춰 옮긴다."""
    out, seen = [], set()
    for q in questions:
        linked = q.get("claim_ids") or q.get("related_claims") or q.get("linked_claim") or []
        linked = [linked] if isinstance(linked, str) else list(linked)
        to = q.get("to") or q.get("owner")
        if "question_id" not in q or not to or not linked or not set(linked) <= claim_ids or q["question_id"] in seen:
            continue
        seen.add(q["question_id"])
        due = q.get("due")
        out.append({"question_id": q["question_id"], "to": to, "question": q["question"], "impact": q.get("impact", ""),
                    "due": due if isinstance(due, str) and KST_STAMP.match(due) else None, "claim_ids": linked})
    return out
