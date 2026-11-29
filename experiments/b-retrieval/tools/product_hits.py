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
- hit 는 검색 조각이 실제로 전달한 원문 줄의 구간(유니코드 문자 · [start, end))이다. 제품의 조각은 줄 단위(문단 · 목록
  항목 · 표 행)라 줄 경계에서 끊긴다. 표 행은 「열 이름: 값」 꼴로 머리행의 열 이름을 함께 전달하므로, 행 글에 그 표의 열
  이름이 모두 들어 있으면 머리행 줄도 전달한 구간으로 넣는다(끄려면 --no-table-header). 그래서 검색 조각 하나가 떨어진
  구간 둘(머리행 + 행)이 될 수 있다 — hit 마다 `chunk`(몇 번째 검색 조각)가 있고, **조각 수 예산은 이 도구가 지킨다.**
  score.py 에는 hit 수보다 넉넉한 --top-k 를 준다(예: 64). 전달하지 않은 줄을 사이에 낀 구간으로 덮지 않는다.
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
_RULE = re.compile(r"\s*\|?\s*:?-{3,}[\s|:-]*")          # 표의 구분선(| --- | --- |)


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
    parser.add_argument("--no-table-header", action="store_true", help="표 행이 함께 전달한 머리행 줄을 구간에 넣지 않는다")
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
        loaded, originals = [], {}
        for number, path in enumerate(allowed["current"]):
            originals[f"F{number}"] = text_of(path)
            item = load_upload(UploadFile(f"F{number}", Path(path).name, "markdown", originals[f"F{number}"]))
            if item.status == "processed":
                loaded.append(item)
            else:
                unreadable.append(path)
        # 서버가 접수 원문을 모으는 것과 같게(a_pipeline.sources.collect) 문서 머리말 조각까지
        rfq_sources[case] = (upload_sources(loaded, originals), {f"F{n}": p for n, p in enumerate(allowed["current"])})
    indexing = time.monotonic() - started

    header_spans = 0

    def spans_of(chunk: dict, source: str, paths: dict[str, str]) -> list[dict] | None:
        """검색 조각 하나가 전달한 원문 구간들 — 이어진 줄은 한 구간으로, 전달하지 않은 줄이 끼면 나눈다."""
        nonlocal header_spans
        member = chunk["members"][0]
        path = paths[member["document_id"]] if source == "current" else member["source"]
        table, text = lines[path], raw[path].split("\n")
        covered: set[int] = set()
        for member in chunk["members"]:
            span = line_span(member)
            if span is None:
                return None
            covered |= set(range(span[0], span[1] + 1))
            if args.no_table_header or member.get("piece") != "table_row":
                continue
            top = span[0]
            while top > 1 and text[top - 2].lstrip().startswith("|"):
                top -= 1
            names = [cell.strip() for cell in text[top - 1].strip().strip("|").split("|")]
            if top < span[0] and top not in covered and any(names) and all(n in member["text"] for n in names if n):
                covered.add(top)                    # 이 행의 글에 열 이름이 모두 들어 있다 — 머리행 줄도 전달했다
                header_spans += 1
        ordered = sorted(covered)
        groups = [[ordered[0], ordered[0]]]
        for number in ordered[1:]:
            between = text[groups[-1][1]:number - 1]
            if all(not line.strip() or _RULE.fullmatch(line) for line in between):
                groups[-1][1] = number
            else:
                groups.append([number, number])
        return [{"path": path, "sha256": catalog["files"][path]["sha256"], "start": table[a - 1][0], "end": table[b - 1][1],
                 "source": source, "rank": chunk.get("rank"), "pieces": len(chunk["members"])} for a, b in groups]

    latency, refills, unmapped, chunks_total, out = [], 0, 0, 0, []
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
        queues = {"history": [spans_of(c, "history", paths) for c in found["history"]],
                  "current": [spans_of(c, "current", paths) for c in found["rfq"]]}
        unmapped += sum(h is None for q in queues.values() for h in q)
        queues = {k: [h for h in v if h is not None] for k, v in queues.items()}
        want = {"history": budget[scope][0], "current": budget[scope][1]}
        hits, seen, taken = [], set(), {"history": 0, "current": 0}
        # 과거부터 양쪽을 번갈아 뽑는다. 같은 구간은 한 번만 — 새 구간이 없는 검색 조각이면 그 출처의 다음 후보.
        while any(taken[s] < want[s] and queues[s] for s in ("history", "current")):
            for source in ("history", "current"):
                while taken[source] < want[source] and queues[source]:
                    spans = [h for h in queues[source].pop(0) if (h["path"], h["start"], h["end"]) not in seen]
                    if not spans:
                        refills += 1
                        continue
                    seen.update((h["path"], h["start"], h["end"]) for h in spans)
                    taken[source] += 1
                    hits.extend({**h, "chunk": taken["history"] + taken["current"]} for h in spans)
                    break
        chunks_total += taken["history"] + taken["current"]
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
            "chunks": chunks_total, "hits": sum(len(r["hits"]) for r in out),
            "max_hits_per_question": max((len(r["hits"]) for r in out), default=0),
            "table_header": not args.no_table_header, "table_header_spans": header_spans,
            "duplicate_refills": refills, "unmapped_chunks": unmapped,
            "characters": sum(h["end"] - h["start"] for r in out for h in r["hits"])}
    args.output.with_suffix(".meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("questions", "chunks", "hits", "max_hits_per_question", "characters",
                                           "table_header_spans", "duplicate_refills", "unmapped_chunks", "index_seconds",
                                           "query_ms")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
