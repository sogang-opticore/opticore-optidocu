"""Register traceable company records and search a tenant's own history offline."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter
from array import array
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from optidocu.a_pipeline.retrieval import (
    _contains, bm25_scores, contains_target, fusion, identifiers, local_embedder, terms)


def _utc(value: datetime | str) -> str:
    date = datetime.fromisoformat(value) if isinstance(value, str) else value
    if date.utcoffset() is None:
        raise ValueError("History dates require a timezone.")
    return date.astimezone(timezone.utc).isoformat(timespec="microseconds")


class HistoryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["assignment", "historical_reply", "company_document"]
    case_id: str = ""
    doc_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    source: str = Field(min_length=1)
    locator: str = Field(min_length=1)
    text: str = Field(min_length=1)
    title: str = ""
    department: str = ""
    target: str = ""
    scope_kind: Literal["company_wide", "specific", "unspecified"] = "unspecified"
    # 조각의 갈래(문단 · 목록 항목 · 표 행) — 검색 조각을 다시 묶을 때 표를 통째로 두는 데 쓴다. 옛 등록분은 비어 있다.
    piece: Literal["", "paragraph", "list_item", "table_row"] = ""
    # 문서 머리말에 적힌 번호(요청번호 · 문서번호 · 대상 품번) — 질문이 「REQ-… 건에서는」처럼 과거 사례를 번호로 부를 때
    # 그 사례를 찾는 데 쓴다. 검색 글(passage)과 근거 ID 에는 넣지 않는다. 옛 등록분은 비어 있다.
    codes: tuple[str, ...] = ()
    # 문서 머리말의 작성 · 발행일(YYYY-MM-DD) — 사례 메타데이터의 기간 · 달(b_pipeline.case_routing). 열람 가능 시각과 따로 둔다
    # (평가 · 이관 등록은 열람 시각을 한 날로 몰아 넣는다). 옛 등록분은 비어 있다.
    issued: str = ""
    available_at: AwareDatetime
    effective_from: AwareDatetime | None = None
    effective_until: AwareDatetime | None = None

    # File ingestion supplies these separately from the searchable passage and public record.
    _view_document: dict | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _validate_scope(self):
        if self.kind != "company_document" and not self.case_id:
            raise ValueError("Historical assignments and replies require a case ID.")
        if self.scope_kind == "specific" and not self.target:
            raise ValueError("A specific source requires its explicit target.")
        if self.scope_kind == "company_wide" and (self.kind != "company_document" or self.target):
            raise ValueError("Only company standards without a narrower target can be company-wide.")
        if self.effective_from and self.effective_until and self.effective_until <= self.effective_from:
            raise ValueError("Empty effective period.")
        return self

    @property
    def evidence_id(self) -> str:
        identity = [self.case_id, self.doc_id, self.revision, self.source, self.locator, self.kind]
        return "H-" + hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:24]

    @property
    def passage(self) -> str:
        return "\n".join(filter(None, [self.title, self.department, self.target, self.text]))


class HistoryIndex:
    def __init__(self, path: Path | str, *, embedder=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._embedder = embedder
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS history (
                company TEXT NOT NULL, division TEXT NOT NULL, id TEXT NOT NULL, model TEXT NOT NULL,
                case_id TEXT NOT NULL, doc_id TEXT NOT NULL, rev TEXT NOT NULL,
                kind TEXT NOT NULL, available TEXT NOT NULL, start TEXT, end TEXT,
                payload TEXT NOT NULL, passage TEXT NOT NULL, vector BLOB NOT NULL,
                PRIMARY KEY(company, division, id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS history_view_document (
                company TEXT NOT NULL, division TEXT NOT NULL, id TEXT NOT NULL, facts TEXT NOT NULL,
                PRIMARY KEY(company, division, id),
                FOREIGN KEY(company, division, id) REFERENCES history(company, division, id) ON DELETE CASCADE)""")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=45)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _model(self):
        return self._embedder if self._embedder is not None else local_embedder()

    def register(self, company: str, division: str, records: Iterable[HistoryRecord | dict]) -> dict:
        """Atomically replace the supplied document revisions. Reuse unchanged vectors."""
        if not company.strip() or not division.strip():
            raise ValueError("Company and division are required.")
        parsed = [HistoryRecord.model_validate(record) for record in records]
        if not parsed:
            raise ValueError("No eligible company history records were supplied.")
        ids = [record.evidence_id for record in parsed]
        if len(set(ids)) != len(ids):
            raise ValueError("Company history contains duplicate source locations.")
        model = self._model()
        with closing(self._connect()) as db:
            cached = {row["passage"]: row["vector"] for row in db.execute(
                "SELECT passage, vector FROM history WHERE company=? AND division=? AND model=?",
                (company, division, model.signature))}
            missing = list(dict.fromkeys(record.passage for record in parsed if record.passage not in cached))
            if missing:
                vectors = model.encode(missing)
                for passage, vector in zip(missing, vectors, strict=True):
                    cached[passage] = array("f", vector).tobytes()
            documents = {(r.case_id, r.doc_id, r.revision) for r in parsed}
            with db:
                db.executemany(
                    "DELETE FROM history WHERE company=? AND division=? AND case_id=? AND doc_id=? AND rev=?",
                    ((company, division, *doc) for doc in documents))
                db.executemany("INSERT INTO history VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    (company, division, r.evidence_id, model.signature, r.case_id, r.doc_id, r.revision,
                     r.kind, _utc(r.available_at),
                     _utc(r.effective_from) if r.effective_from else None,
                     _utc(r.effective_until) if r.effective_until else None,
                     r.model_dump_json(), r.passage, cached[r.passage]) for r in parsed))
                db.executemany("INSERT INTO history_view_document VALUES (?,?,?,?)", (
                    (company, division, r.evidence_id, json.dumps(r._view_document, ensure_ascii=False))
                    for r in parsed if r._view_document is not None))
        return {"records": len(parsed), "documents": len(documents), "embedded": len(missing),
                "cases": len({r.case_id for r in parsed if r.case_id}), "model": model.signature,
                "by_kind": {k: sum(r.kind == k for r in parsed) for k in sorted({r.kind for r in parsed})}}

    def view_documents(self, company: str, division: str, *, as_of: datetime | str,
                       department: str | None = None) -> list[dict]:
        """Only projected documents whose parent historical evidence is visible to this B query."""
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT h.payload, v.facts FROM history_view_document v
                JOIN history h USING (company, division, id)
                WHERE h.company=? AND h.division=? AND h.available<=?
                ORDER BY h.case_id, h.doc_id, h.rev""", (company, division, _utc(as_of))).fetchall()
        documents = []
        for row in rows:
            record = json.loads(row["payload"])
            if department is None or record.get("department") == department:
                documents.append({**record, **json.loads(row["facts"])})
        return documents

    def routing_rules(self, company, division, as_of):
        """Return registered, effective company-wide role definitions and routing rows."""
        instant = _utc(as_of)
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT id, payload FROM history
                WHERE company=? AND division=? AND kind='company_document' AND available<=?
                AND (start IS NULL OR start<=?) AND (end IS NULL OR end>?) ORDER BY id""",
                (company, division, instant, instant, instant)).fetchall()
        rules = []
        for row in rows:
            record = json.loads(row["payload"])
            if record.get("scope_kind") != "company_wide":
                continue
            text = record["text"]
            if ((text.startswith("역할 ID:") and "책임:" in text) or
                    (text.startswith("요구 또는 변경:") and "주검토:" in text)):
                rules.append({**record, "evidence_id": row["id"]})
        return rules

    def search(self, company: str, division: str, question: str, *, purpose: str,
               as_of: datetime | str, limit: int = 5, codes: list[str] | tuple = (),
               rfq_excerpts: tuple[str, ...] = ()) -> list[dict]:
        """codes: item codes of the RFQ (retrieval.identifiers) that rank same-item history higher."""
        if purpose not in {"routing", "evidence"} or not question.strip() or limit < 1:
            raise ValueError("Search requires a question, purpose and positive limit.")
        instant = _utc(as_of)
        kinds = ("assignment", "historical_reply") if purpose == "routing" else ("company_document", "historical_reply")
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT id, case_id, doc_id, model, payload, passage, vector FROM history
                WHERE company=? AND division=? AND kind IN (?,?) AND available<=?
                AND (kind!='company_document' OR ((start IS NULL OR start<=?) AND (end IS NULL OR end>?)))
                ORDER BY id""", (company, division, *kinds, instant, instant, instant)).fetchall()
        if not rows:
            return []
        model = self._model()
        if any(r["model"] != model.signature for r in rows):
            raise ValueError("Embedding model changed. Re-register history with the configured model.")
        query_vector, = model.encode([question], query=True)
        import numpy as np
        vectors = np.stack([np.frombuffer(r["vector"], dtype=np.float32) for r in rows])
        similarities = (vectors @ np.asarray(query_vector, dtype=np.float32)).tolist()
        # Without codes the call is exactly the previous one, so existing rankings are unchanged.
        extra = {"codes": list(codes)} if codes else {}
        ranking = fusion(question, [r["passage"] for r in rows], similarities, **extra)
        # Prefer the exact revision named by the customer, within the time-filtered pool.
        referenced = set()
        if purpose == "evidence" and rfq_excerpts:
            priorities = {}
            for index in ranking:
                record = json.loads(rows[index]["payload"])
                if record["kind"] != "company_document" or not record.get("revision"):
                    continue
                if record.get("target") and not any(
                    code.strip().casefold() == record["target"].strip().casefold() for code in codes
                ):
                    continue
                ref = re.escape(record["doc_id"]) + r"\s*/\s*" + re.escape(record["revision"])
                pattern = re.compile(r"(?<![A-Za-z0-9_.-])" + ref + r"(?![A-Za-z0-9_-]|\.[A-Za-z0-9])")
                if any(pattern.search(text) for text in rfq_excerpts):
                    priorities[index] = 0 if pattern.search(question) else 1
            if priorities:
                best = min(priorities.values())
                referenced = {i for i, priority in priorities.items() if priority == best}
                ranking = sorted(ranking, key=lambda index: index not in referenced)
        hits: list[dict] = []
        seen = set()
        for index in ranking:
            row = rows[index]
            # For routing, repeated chunks from the same case do not corroborate an assignment.
            key = row["case_id"] if purpose == "routing" else (row["case_id"], row["doc_id"])
            if key in seen:
                continue
            seen.add(key)
            record = json.loads(row["payload"])
            record.setdefault("scope_kind", "unspecified")  # Entries registered before scope metadata.
            if index in referenced:
                record["rfq_named_reference"] = True
            hits.append({**record, "evidence_id": row["id"]})
            if purpose == "routing" and len(hits) == limit:
                break
        selected = hits[:limit]
        if purpose == "evidence" and limit >= 3 and not any(r["scope_kind"] == "company_wide" for r in selected):
            # Preserve precedent slots and exact-target standards. One lower-ranked procedure can
            # yield to a topically relevant general policy when all retrieved standards are narrow.
            query_terms = terms(question)
            policy = next((r for r in hits[limit:] if r["scope_kind"] == "company_wide"
                           and query_terms.keys() & terms(r["title"] + " " + r["text"]).keys()), None)
            if policy:
                for i in reversed(range(len(selected))):
                    hit = selected[i]
                    target = hit["target"]
                    if hit["kind"] != "company_document" or hit.get("rfq_named_reference"):
                        continue
                    if target and (contains_target(question, target) or
                                   any(code.casefold() == target.strip().casefold() for code in codes)):
                        continue
                    selected[i] = policy
                    break
        return selected


    KINDS = ("assignment", "historical_reply", "company_document")
    CASE_SHARE = 0.8      # 번호가 나오는 조각 가운데 이만큼이 한 사례의 기록이면 그 사례의 번호로 본다(named_cases)

    def passages(self, company: str, division: str, question: str, *, as_of: datetime | str, limit: int = 8,
                 codes: list[str] | tuple = (), kinds: tuple[str, ...] = KINDS, department: str | None = None,
                 per_document: int = 2, lexical_terms: set[str] | None = None, rrf_k: int = 60,
                 weights: tuple[float, float, float] = (1.0, 1.0, 1.0), cases: tuple[str, ...] = ()) -> list[dict]:
        """B 질의응답(1.2.2)용 검색 — A3 · A4 의 search 와 같은 색인 · 같은 결합 순위(E5 + BM25 + 번호).

        세 종류(과거 배정 · 과거 회신 · 사내 문서)를 함께 찾고, 기준 시각에 열람 가능했고 효력이 있는 자료만 남긴다.
        한 문서(사례 · 문서 · 개정)에서 per_document 조각까지. 결과마다 의미 유사도 · 낱말 겹침 · 번호 일치를 단다.
        department 를 주면 그 부서가 쓴 과거 기록과 사내 문서만(사내 문서는 부서와 무관하게 남긴다).
        rrf_k · weights 는 결합 순위(RRF)의 상수와 (의미 · 낱말 · 번호) 순위의 무게 — 기본값은 지금까지의 값이다.
        per_document 가 0 이면 한 문서에서 고르는 조각 수를 묶지 않는다.
        cases 를 주면 그 과거 사례의 기록 안에서만 찾는다(질문이 사례를 직접 부른 때 — named_cases).
        """
        if not question.strip() or limit < 1 or not set(kinds) <= set(self.KINDS) or not kinds:
            raise ValueError("Passage search requires a question, known kinds and a positive limit.")
        instant = _utc(as_of)
        marks = ",".join("?" * len(kinds))
        only = f" AND case_id IN ({','.join('?' * len(cases))})" if cases else ""
        with closing(self._connect()) as db:
            rows = db.execute(f"""SELECT id, case_id, doc_id, rev, model, payload, passage, vector FROM history
                WHERE company=? AND division=? AND kind IN ({marks}) AND available<=?
                AND (kind!='company_document' OR ((start IS NULL OR start<=?) AND (end IS NULL OR end>?))){only}
                ORDER BY id""", (company, division, *kinds, instant, instant, instant, *cases)).fetchall()
        records = [json.loads(r["payload"]) for r in rows]
        if department:
            keep = [i for i, rec in enumerate(records) if rec["kind"] == "company_document"
                    or rec.get("department", "") == department]
            rows, records = [rows[i] for i in keep], [records[i] for i in keep]
        if not rows:
            return []
        model = self._model()
        if any(r["model"] != model.signature for r in rows):
            raise ValueError("Embedding model changed. Re-register history with the configured model.")
        query_vector, = model.encode([question], query=True)
        import numpy as np
        vectors = np.stack([np.frombuffer(r["vector"], dtype=np.float32) for r in rows])
        similarities = (vectors @ np.asarray(query_vector, dtype=np.float32)).tolist()
        extra = {"codes": list(codes)} if codes else {}
        ranking = fusion(question, [r["passage"] for r in rows], similarities, rrf_k=rrf_k, weights=weights, **extra)
        # 근거 있음 판정 낱말: 부르는 쪽이 조사 · 어미를 뗀 낱말을 주면 그것, 아니면 질문의 낱말.
        query_terms = set(lexical_terms) if lexical_terms is not None else {t for t in terms(question) if len(t) > 2}
        sparse = bm25_scores(question, [r["passage"] for r in rows])
        passage_terms = [set(terms(r["passage"])) for r in rows]
        frequency: dict[str, int] = {}
        for found in passage_terms:
            for term in query_terms & found:
                frequency[term] = frequency.get(term, 0) + 1
        # 드문 낱말 — 회사 자료의 20%(작은 자료는 3조각) 이하에만 나오는 질문 낱말(어디에나 있는 낱말은 근거가 아니다)
        rare = {t for t, n in frequency.items() if n <= max(3, 0.2 * len(rows))}
        hits, count = [], {}
        for rank, index in enumerate(ranking, 1):
            row, record = rows[index], records[index]
            key = (row["case_id"], row["doc_id"], row["rev"])
            if per_document and count.get(key, 0) >= per_document:
                continue
            count[key] = count.get(key, 0) + 1
            record.setdefault("scope_kind", "unspecified")
            lowered = row["passage"].casefold()
            hits.append({**record, "evidence_id": row["id"], "rank": rank, "similarity": round(similarities[index], 4),
                         "bm25": round(sparse[index], 3),
                         "lexical": len(query_terms & passage_terms[index]),
                         "salient": sorted(rare & passage_terms[index]),
                         "code_match": [c for c in codes if c in lowered]})
            if len(hits) == limit:
                break
        return hits


    def named_cases(self, company: str, division: str, question: str, *, as_of: datetime | str) -> list[str]:
        """질문이 직접 부른 과거 사례의 번호 — 그 사례 안에서 먼저 찾을 수 있게.

        ① 등록된 사례 번호가 질문에 낱말로 나온다(「H07 에서는 …」). ② 질문의 번호(요청번호 · 문서번호 따위)가 나오는 등록
        조각(글 · 문서 번호 · 문서 머리말의 번호)의 80% 이상이 한 사례의 기록이다 — 그 사례의 번호다(다른 사례가 한두 번
        언급한 것은 괜찮다). 사내 문서와 여러 사례에 걸친 번호(품번 · 규격 · 도면)는 사례를 가리키지 않는다.
        """
        text = question.casefold()
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT case_id, doc_id, passage, payload FROM history
                WHERE company=? AND division=? AND available<=?""", (company, division, _utc(as_of))).fetchall()
        cases = list(dict.fromkeys(r["case_id"] for r in rows if r["case_id"]))
        named = [c for c in cases if _contains(text, c.casefold())]
        codes = [c for c in identifiers(question) if not any(c == n.casefold() for n in named)]
        if codes and cases:
            lowered = [(r["case_id"], "\n".join([r["doc_id"], r["passage"], *json.loads(r["payload"]).get("codes", ())])
                        .casefold()) for r in rows]
            for code in codes:
                holders = Counter(case for case, body in lowered if code in body and _contains(body, code))
                if holders:
                    case, count = holders.most_common(1)[0]
                    if case and case not in named and count >= self.CASE_SHARE * sum(holders.values()):
                        named.append(case)
        return named

    def case_documents(self, company: str, division: str, *, as_of: datetime | str) -> dict[str, list[dict]]:
        """과거 사례마다 등록 문서 — 사례 메타데이터(b_pipeline.case_routing)의 재료.

        문서마다 문서 번호 · 종류 · 제목 · 절 제목 · 대상 · 작성 부서 · 열린 시각 · 머리말 번호와, 조각(근거 번호 · 절 · 글)을 준다.
        """
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT id, case_id, doc_id, rev, kind, available, payload, passage FROM history
                WHERE company=? AND division=? AND available<=? AND case_id!='' ORDER BY rowid""",
                              (company, division, _utc(as_of))).fetchall()
        documents: dict[tuple[str, str], dict] = {}
        for r in rows:
            record = json.loads(r["payload"])
            title, _, section = str(record.get("title") or "").partition(" / ")
            doc = documents.setdefault((r["case_id"], r["doc_id"]), {
                "doc_id": r["doc_id"], "revision": r["rev"], "source": record.get("source") or "", "kind": r["kind"],
                "title": title, "target": record.get("target") or "",
                "department": record.get("department") or "", "date": record.get("issued") or r["available"][:10],
                "month": int((record.get("issued") or r["available"])[5:7]),
                "codes": list(record.get("codes") or ()), "sections": [], "chunks": []})
            if section and section not in doc["sections"]:
                doc["sections"].append(section)
            doc["chunks"].append({"evidence_id": r["id"], "section": section, "text": r["passage"]})
        out: dict[str, list[dict]] = {}
        for (case, _), doc in documents.items():
            out.setdefault(case, []).append({**doc, "text": "\n".join(c["text"] for c in doc["chunks"])})
        return out

    def case_requests(self, company: str, division: str, *, as_of: datetime | str) -> dict[str, str]:
        """과거 사례마다 그 사례를 대표하는 번호(요청번호) — B 질의응답의 출처 표기에 붙인다.

        사례 문서들의 머리말 번호 가운데 그 사례의 문서에 가장 많이 나오고, 그 번호가 나오는 문서의 80% 이상이 그 사례의
        것인 번호다(named_cases 와 같은 몫). 문서 자신의 번호(문서번호)와 여러 사례에 걸친 번호(품번)는 빠진다.
        """
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT case_id, doc_id, payload FROM history
                WHERE company=? AND division=? AND available<=?""", (company, division, _utc(as_of))).fetchall()
        documents = {}
        for r in rows:
            documents.setdefault((r["case_id"], r["doc_id"]), set(json.loads(r["payload"]).get("codes", ())))
        own = {doc.casefold() for _, doc in documents}
        total, cover = Counter(), {}
        for (case, _), codes in documents.items():
            for code in codes - own:
                total[code] += 1
                if case:
                    cover.setdefault(case, Counter())[code] += 1
        out = {}
        for case, counts in cover.items():
            # 문서 수가 같으면 그 사례에만 나오는 번호(요청번호)가 다른 사례와 나눠 쓰는 번호(품번)보다 앞선다
            picks = [(n, n / total[code], code) for code, n in counts.items() if n >= self.CASE_SHARE * total[code]]
            if picks:
                out[case] = max(picks)[2].upper()
        return out

    def records(self, company: str, division: str, *, as_of: datetime | str, kinds: tuple[str, ...] = KINDS,
                department: str | None = None, cases: tuple[str, ...] = ()) -> list[dict]:
        """기준 시각에 열람 가능하고 효력이 있는 등록 조각을 등록 차례(문서 · 위치) 그대로 — 벡터 없이.

        B 질의응답이 등록 조각을 검색 조각(크기 · 겹침)으로 다시 묶을 때 쓴다. 거르는 조건은 passages 와 같다.
        """
        if not set(kinds) <= set(self.KINDS) or not kinds:
            raise ValueError("Unknown history kind.")
        instant = _utc(as_of)
        marks = ",".join("?" * len(kinds))
        only = f" AND case_id IN ({','.join('?' * len(cases))})" if cases else ""
        with closing(self._connect()) as db:
            rows = db.execute(f"""SELECT id, payload FROM history
                WHERE company=? AND division=? AND kind IN ({marks}) AND available<=?
                AND (kind!='company_document' OR ((start IS NULL OR start<=?) AND (end IS NULL OR end>?))){only}
                ORDER BY rowid""", (company, division, *kinds, instant, instant, instant, *cases)).fetchall()
        records = []
        for row in rows:
            record = json.loads(row["payload"])
            if department and record["kind"] != "company_document" and record.get("department", "") != department:
                continue
            record.setdefault("scope_kind", "unspecified")
            records.append({**record, "evidence_id": row["id"]})
        return records


def load_dataset_history(dataset_root: Path | str, case_key: str | None = None) -> list[HistoryRecord]:
    """Load the explicit company snapshot, optionally restricted to an intake allowlist."""
    from optidocu.a_pipeline.history_sources import load_frozen_history

    return load_frozen_history(Path(dataset_root), case_key)
