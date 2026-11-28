"""제품의 B 챗봇 검색기(검색 범위 세 갈래)로 개발 문항의 검색 결과 파일을 만든다 — score.py 가 읽는 꼴.

    python experiments/b-retrieval/tools/product_hits.py --output artifacts/b-retrieval/product.jsonl
    python experiments/b-retrieval/tools/product_hits.py --budget plan \
        --params '{"rfq": {"chunk_size": 400, "chunk_overlap": 80, "rrf_k": 20}, "history": {"chunk_size": 400, "chunk_overlap": 80}}' \
        --output artifacts/b-retrieval/c-400-20.jsonl

- 문항의 mode 를 제품의 검색 범위로 옮긴다: history → history · current → rfq · mixed → both(계획서의 방식 C — 출처별 독립 검색).
- 사례마다 카탈로그(corpus.json)가 허용한 원문만 쓴다. 과거 업무 이력은 그 사례의 history 파일을 제품과 같은 로더로 읽어
  임시 이력 색인(HistoryIndex)에 등록하고, 현재 RFQ 는 current 파일을 접수 파일처럼 읽는다. 문서 효력 필터는 걸지 않는다
  (카탈로그가 이미 접수 시점의 허용 목록이다).
- 검색은 제품 코드 그대로다(`b_pipeline.service.retrieve` — E5 + BM25 + 번호의 RRF). 모델(LLM)은 부르지 않는다. 검색 입력은
  question 뿐이고, mixed 의 과거 이력 검색에는 제품이 하듯 이번 RFQ 의 품번 · 도면 번호가 번호 순위로 더해진다
  (끄려면 --no-rfq-codes). 정답 파일(gold.jsonl)은 읽지 않는다.
- 검색 조각 하나 = hit 하나. 좌표는 그 검색 조각이 덮는 원문 줄의 처음부터 끝까지(유니코드 문자 · [start, end))다. 제품의
  조각은 줄 단위(문단 · 목록 항목 · 표 행)라 줄 경계에서 끊긴다.
- --params 는 `POST /api/v1/qa/retrieve` 의 params 와 같은 꼴이다(docs/B_PIPELINE.md 「검색 파라미터」).
  --budget product 는 제품 설정의 조각 수(기본 5 · mixed 3+3), plan 은 계획서의 결과 예산(6 · mixed 3+3)이다.
- 결과 파일 옆에 <이름>.meta.json 을 남긴다(쓴 파라미터 · 코드 커밋 · 색인/질의 시간 · 보충 횟수).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "src"))

from optidocu.a_pipeline.history import HistoryIndex, HistoryRecord  # noqa: E402
from optidocu.a_pipeline.history_sources import _file_records  # noqa: E402
from optidocu.b_pipeline.interpret import content_terms, interpret  # noqa: E402
from optidocu.b_pipeline.retrievers import upload_sources  # noqa: E402
from optidocu.b_pipeline.service import retrieve  # noqa: E402
from optidocu.b_pipeline.settings import load_settings, merge  # noqa: E402
from optidocu.b_pipeline.vectors import VectorCache  # noqa: E402
from optidocu.ingestion.upload import UploadFile, load_upload  # noqa: E402

SCOPE = {"history": "history", "current": "rfq", "mixed": "both"}
COMPANY = "EVAL"
EARLY = "2000-01-01T00:00:00+00:00"
_LINES = re.compile(r"L(\d+)(?:-L(\d+))?")


class CachedEmbedder:
    """같은 조각 글은 한 번만 임베딩한다 — 사례마다 겹치는 회사 문서를 다시 임베딩하지 않게."""

    def __init__(self, embedder, path: Path):
        self.base, self.signature = embedder, embedder.signature
        self.cache = VectorCache(path, embedder)

    def encode(self, texts, query: bool = False):
        return self.base.encode(texts, query=True) if query else self.cache.encode(list(texts))[0]


def line_table(text: str) -> list[tuple[int, int]]:
    """줄 번호(1부터) → 원문 문자 좌표 [start, end). 줄바꿈 문자는 넣지 않는다."""
    table, cursor = [], 0
    for line in text.split("\n"):
        table.append((cursor, cursor + len(line)))
        cursor += len(line) + 1
    return table


def line_span(member: dict) -> tuple[int, int] | None:
    """검색 조각을 이루는 등록 조각 하나의 줄 범위(1부터 · 양 끝 포함)."""
    for origin in member.get("origins") or []:
        if origin.get("kind") == "lines" and (found := _LINES.fullmatch(str(origin.get("lines", "")))):
            return int(found.group(1)), int(found.group(2) or found.group(1))
    found = _LINES.match(str(member.get("locator") or member.get("place") or ""))
    return (int(found.group(1)), int(found.group(2) or found.group(1))) if found else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", default="dev")
    parser.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
    parser.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq",
                        help="카탈로그의 path 가 기준으로 삼는 원문 디렉터리")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--params", default="{}", help="검색 파라미터(JSON) — /api/v1/qa/retrieve 의 params 와 같은 꼴")
    parser.add_argument("--budget", choices=("product", "plan"), default="product")
    parser.add_argument("--no-rfq-codes", action="store_true", help="mixed 의 과거 이력 검색에 RFQ 의 번호를 더하지 않는다")
    parser.add_argument("--cases", default="", help="쉼표로 고른 사례만(기본 전체 — 일부만 돌리면 채점 분모와 어긋난다)")
    parser.add_argument("--work", type=Path, default=REPO / "artifacts/b-retrieval/work")
    args = parser.parse_args(argv)

    directory = args.data_root / args.split
    catalog = json.loads((directory / "corpus.json").read_text(encoding="utf-8"))
    questions = [json.loads(line) for line in (directory / "questions.jsonl").read_text(encoding="utf-8").splitlines()
                 if line.strip()]
    if args.cases:
        questions = [q for q in questions if q["case"] in set(args.cases.split(","))]
    settings = merge(load_settings(), json.loads(args.params), source="--params")
    if args.budget == "plan":
        settings = merge(settings, {"history": {"top_k": 6}, "rfq": {"top_k": 6},
                                    "both": {"history_top_k": 3, "rfq_top_k": 3}}, source="--budget plan")
    budget = {"history": (settings.history.top_k, 0), "rfq": (0, settings.rfq.top_k),
              "both": (settings.both_history_top_k, settings.both_rfq_top_k)}
    # 같은 구간이 양쪽에서 나오면 그 출처의 다음 후보를 쓴다 — 그만큼 넉넉히 뽑아 둔다(순위의 앞부분은 같다).
    spare = settings.both_history_top_k + settings.both_rfq_top_k
    wide = merge(settings, {"both": {"history_top_k": settings.both_history_top_k + spare,
                                     "rfq_top_k": settings.both_rfq_top_k + spare}}, source="spare")

    args.work.mkdir(parents=True, exist_ok=True)
    raw: dict[str, str] = {}
    lines: dict[str, list[tuple[int, int]]] = {}

    def text_of(path: str) -> bytes:
        content = (args.dataset_root / path).read_bytes()
        if hashlib.sha256(content).hexdigest() != catalog["files"][path]["sha256"]:
            raise SystemExit(f"원문이 카탈로그와 다르다: {path}")
        raw[path] = content.decode("utf-8")
        if len(raw[path]) != catalog["files"][path]["characters"]:
            raise SystemExit(f"문자 수가 카탈로그와 다르다: {path}")
        lines[path] = line_table(raw[path])
        return content

    # 색인은 원문 · 사례 · 등록 조각의 칸이 같을 때만 다시 쓴다
    stamp = hashlib.sha256(json.dumps([sorted(catalog["files"].items()), sorted({q["case"] for q in questions}),
                                       sorted(HistoryRecord.model_fields)], ensure_ascii=False).encode()).hexdigest()[:12]
    index_path = args.work / f"history-{args.split}-{stamp}.sqlite3"
    fresh = not index_path.exists()
    index = HistoryIndex(index_path)
    embedder = CachedEmbedder(index._model(), args.work / "vectors.sqlite3")
    index = HistoryIndex(index_path, embedder=embedder)
    vectors = VectorCache(args.work / "vectors.sqlite3", index._model())

    started = time.monotonic()
    unreadable, pieces, rfq_sources = [], {}, {}
    for case in sorted({q["case"] for q in questions}):
        allowed = catalog["cases"][case]
        records = []
        for path in allowed["history"]:
            content = text_of(path)
            parts = Path(path).parts
            past_case = parts[1] if parts[0] == "histories" and len(parts) > 2 else ""
            metadata = {"source": path, "doc_id": path, "revision": "1", "available_at": EARLY, "case_id": past_case,
                        "kind": "historical_reply" if past_case else "company_document"}
            try:
                records.extend(_file_records(content, metadata))
            except ValueError:
                unreadable.append(path)
        pieces[case] = len(records)
        if fresh:
            index.register(COMPANY, case, records)
        loaded = []
        for number, path in enumerate(allowed["current"]):
            item = load_upload(UploadFile(f"F{number}", Path(path).name, "markdown", text_of(path)))
            if item.status == "processed":
                loaded.append(item)
            else:
                unreadable.append(path)
        rfq_sources[case] = (upload_sources(loaded), {f"F{n}": p for n, p in enumerate(allowed["current"])})
    indexing = time.monotonic() - started

    def hit_of(chunk: dict, source: str, paths: dict[str, str]) -> dict | None:
        member = chunk["members"][0]
        path = paths[member["document_id"]] if source == "current" else member["source"]
        spans = [line_span(m) for m in chunk["members"]]
        if any(s is None for s in spans):
            return None
        first, last = min(s[0] for s in spans), max(s[1] for s in spans)
        table = lines[path]
        covered = {n for a, b in spans for n in range(a, b + 1)}
        # 검색 조각 안에서 조각 사이에 낀 줄 — 빈 줄 · 표 머리행 · 표 구분선이 아니면 「전달하지 않은 글」로 센다
        gaps = [n for n in range(first, last + 1) if n not in covered
                and (text := raw[path][table[n - 1][0]:table[n - 1][1]].strip()) and not text.startswith("|")]
        return {"path": path, "sha256": catalog["files"][path]["sha256"], "start": table[first - 1][0],
                "end": table[last - 1][1], "source": source, "rank": chunk.get("rank"), "pieces": len(chunk["members"]),
                "gap_lines": len(gaps)}

    latency, refills, gap_lines, unmapped, out = [], 0, 0, 0, []
    for question in questions:
        case, scope = question["case"], SCOPE[question["mode"]]
        sources, paths = rfq_sources[case]
        moment = datetime.fromisoformat(question["as_of"])
        began = time.monotonic()
        reading = interpret(question["question"], now=moment, as_of=moment, scope=scope)
        lexical = content_terms(reading.question) | set(reading.codes)
        current = {"intake_id": case, "as_of": question["as_of"], "sources": sources}

        def search(scope_, settings_, **extra):
            return retrieve(query=reading.question, reading=reading, lexical=lexical, company=COMPANY, division=case,
                            index=index, scope=scope_, department=None, settings=settings_, cache=vectors,
                            rfq=None if scope_ == "history" else current, **extra)

        if scope == "both" and args.no_rfq_codes:           # RFQ 의 번호를 더하지 않는 대조 — 두 검색기를 따로 부른다
            found = {"rfq": search("rfq", merge(settings, {"rfq": {"top_k": wide.both_rfq_top_k}}, source="spare"))["rfq"],
                     "history": search("history", settings, history_top_k=wide.both_history_top_k)["history"]}
        else:
            found = search(scope, wide if scope == "both" else settings)
        latency.append(time.monotonic() - began)
        queues = {"history": [hit_of(c, "history", paths) for c in found["history"]],
                  "current": [hit_of(c, "current", paths) for c in found["rfq"]]}
        unmapped += sum(h is None for q in queues.values() for h in q)
        queues = {k: [h for h in v if h is not None] for k, v in queues.items()}
        want = {"history": budget[scope][0], "current": budget[scope][1]}
        hits, seen, taken = [], set(), {"history": 0, "current": 0}
        # 과거부터 양쪽을 번갈아 뽑는다. 같은 구간은 한 번만 — 겹치면 그 출처의 다음 후보.
        while any(taken[s] < want[s] and queues[s] for s in ("history", "current")):
            for source in ("history", "current"):
                while taken[source] < want[source] and queues[source]:
                    hit = queues[source].pop(0)
                    key = (hit["path"], hit["start"], hit["end"])
                    if key in seen:
                        refills += 1
                        continue
                    seen.add(key)
                    taken[source] += 1
                    hits.append(hit)
                    break
        gap_lines += sum(h["gap_lines"] for h in hits)
        out.append({"id": question["id"], "hits": hits})

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in out), encoding="utf-8")
    commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    ordered = sorted(latency)
    meta = {"split": args.split, "questions": len(out), "budget": args.budget, "settings": settings.describe(),
            "rfq_codes_in_mixed": not args.no_rfq_codes, "commit": commit.stdout.strip(),
            "embedding": index._model().signature, "history_pieces_per_case": pieces, "unreadable_files": unreadable,
            "index_seconds": round(indexing, 1), "index_reused": not fresh,
            "query_ms": {"p50": round(statistics.median(ordered) * 1000, 1),
                         "p95": round(ordered[max(0, int(len(ordered) * 0.95) - 1)] * 1000, 1)} if ordered else {},
            "hits": sum(len(r["hits"]) for r in out), "duplicate_refills": refills, "unmapped_chunks": unmapped,
            "undelivered_gap_lines": gap_lines,
            "characters": sum(h["end"] - h["start"] for r in out for h in r["hits"])}
    args.output.with_suffix(".meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("questions", "hits", "characters", "duplicate_refills", "unmapped_chunks",
                                           "undelivered_gap_lines", "index_seconds", "query_ms")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
