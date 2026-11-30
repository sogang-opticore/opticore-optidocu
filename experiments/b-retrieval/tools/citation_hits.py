"""인용 담당 실험(NUM5 실험 3 · 5)의 측정 도구 — 같은 질문 · 같은 검색 결과에서 세 지점을 원문 좌표로 저장한다.

    python experiments/b-retrieval/tools/citation_hits.py --preset common --out artifacts/b-retrieval/citation/common
    python experiments/b-retrieval/tools/citation_hits.py --preset product --out artifacts/b-retrieval/citation/product

- ① stage1 — 검색 상위 청크(출처별 예산: 단일 top_k · 혼합 both.*_top_k). 제품 `retrieve` 그대로.
- ② stage2 — 관련성 필터(`service._relevant`)와 현재 RFQ 의 후보 복구(낱말이 하나도 닿지 않으면 상위 청크를 그대로) 직후.
  질문이 지목한 사례의 조각은 필터에서 빼지 않는다(제품, 기록 #34). 그 전을 다시 재려면 --focus-filtered.
  candidates.jsonl 의 gate 에 제품의 답 관계 점검이 쓰는 값(드문 낱말 · 번호 · 닿음 여부 · 사례 조각 구간)을 남긴다.
- ③ stage3-<선택기> — 같은 ② 후보에서 문장을 골라 모델에 실제로 넘기는 원문 구간. 선택기마다 파일 하나.
  - lexical: 제품의 문장 선택(`answer.sentences` · 복구 경로면 `answer.lead_sentences`) 그대로
  - semantic: 같은 문장 후보(`answer._candidates`)를 질문과의 E5 유사도로 정렬
  - fusion: 낱말 겹침 · 번호 일치 · 의미 유사도의 문장 순위를 RRF(상수 60, 무게 1)로 합침
  - rerank: 같은 문장 후보를 교차 인코더(기본 Dongjin-kr/ko-reranker 를 ONNX int8 로 바꾼 것 — export_reranker.py)로
    질문과 함께 다시 매김. --rerank-pool N 이면 fusion 순위 상위 N개만 다시 매긴다(0 = 전부)
  - 문장 수 상한(max_sentences), 혼합의 출처별 자리 나누기(절반씩 · 남는 자리는 다른 쪽), 240자 절단은 제품과 같다.
- --chunk-rerank H,R: 혼합(both) 질문에서 검색 조각을 설정의 both_*_top_k 만큼 넉넉히 찾은 뒤, 교차 인코더로 조각 글을 다시 매겨
  과거 H개 · 현재 R개만 남긴다(①부터 그 결과). --chunk-rerank-mode rrf 면 원래 검색 순위와 교차 인코더 순위의 RRF(60)로 정렬
- --mixed-queries: 혼합(both) 질문의 검색어. single = 원 질문 하나로(프리셋 그대로), separate = 원 질문으로 두 검색기를 따로,
  decompose = 출처별 분해 질문으로 따로 찾고 문장도 출처마다 그 질문으로 고른다. 분해는 실험 1 의 「과거 질문절」 규칙(문장 경계 ·
  「그리고 · 반면 · 아울러 · 한편」에서 나누고, 사례 번호 · 요청번호 · 과거 표지가 든 부분은 과거, 「이번 · 현재」가 든 부분은 현재,
  경계가 뚜렷하지 않으면 원 질문)이다
- 같은 원문에서 사이가 공백뿐인 구간은 잇는다(이웃 두 문장을 모두 넘기면 그 사이 띄어쓰기도 넘긴 것으로 본다).
- 고른 문장은 원문 좌표로 되돌린다. 원문에 글자 그대로 있으면 그 자리, 아니면(링크 이름 변환 등) 글자 맞춤으로 옮긴다.
  표 행은 그 행의 원문 줄(240자에 잘렸으면 들어간 칸까지)과, 행 글에 열 이름이 모두 있으면 머리행 줄까지 낸다.
- 정답(gold.jsonl)은 읽지 않는다. 채점은 score.py 로, 요약은 citation_report.py 로 한다.
"""
from __future__ import annotations

import argparse
import difflib
import re
import hashlib
import json
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(TOOLS))

import product_hits as PH  # noqa: E402
from optidocu.a_pipeline.history import HistoryIndex, HistoryRecord  # noqa: E402
from optidocu.a_pipeline.history_sources import _file_records  # noqa: E402
from optidocu.a_pipeline.retrieval import terms  # noqa: E402
from optidocu.b_pipeline import answer as A  # noqa: E402
from optidocu.b_pipeline import service  # noqa: E402
from optidocu.b_pipeline.interpret import content_terms, interpret  # noqa: E402
from optidocu.b_pipeline.retrievers import upload_sources  # noqa: E402
from optidocu.b_pipeline.settings import load_settings, merge  # noqa: E402
from optidocu.b_pipeline.vectors import VectorCache  # noqa: E402
from optidocu.ingestion.upload import UploadFile, load_upload  # noqa: E402

SELECTORS = ("lexical", "semantic", "fusion", "rerank")
_BOUNDARY = re.compile(r"(?<=[?!.。！？])\s+|\s+(?:그리고|반면|아울러|한편)\s+")
_CURRENT = re.compile(r"이번|금번|현재|이\s*RFQ", re.I)
_PAST = re.compile(r"과거|예전|지난|이전|당시")
_CASE = re.compile(r"(?<![A-Za-z0-9])H\d{2}(?![A-Za-z0-9])", re.I)
_REQUEST = re.compile(r"REQ-[A-Z]+-\d{4}-\d{4}", re.I)


def split_question(question: str) -> tuple[str, str]:
    """(과거 질문절, 현재 질문절) — 경계가 뚜렷하지 않으면 둘 다 원 질문(실험 1 의 past_clause 와 같은 규칙)."""
    parts = [x.strip() for x in _BOUNDARY.split(question) if x.strip()]
    if len(parts) < 2:
        return question, question
    past, current = [], []
    for part in parts:
        if _CASE.search(part) or _PAST.search(part) or (_REQUEST.search(part) and not _CURRENT.search(part)):
            if _CURRENT.search(part):
                return question, question
            past.append(part)
        else:
            current.append(part)
    if past and current and all(_CURRENT.search(part) for part in current):
        return " ".join(past), " ".join(current)
    return question, question
COMMON = {"chunk_size": 400, "chunk_overlap": 80, "rrf_k": 60, "per_document": 0, "table_atomic": False}
PRESETS = {
    # NUM5 공통 비교점 — 400자 · 겹침 80 · RRF 60 · 단일 6 · 혼합 3+3 · 사례 우선 · RFQ 번호 보강 · 문서당 상한 끔
    "common": {"params": {"history": {**COMMON, "top_k": 6, "case_focus": False},
                          "rfq": {**COMMON, "top_k": 6, "header_chunks": 50},
                          "both": {"history_top_k": 3, "rfq_top_k": 3}}, "rfq_codes": False},
    "product": {"params": {}, "rfq_codes": True},       # 제품 설정 그대로(configs/b-pipeline/retrieval.json)
}


def _cut(text: str, start: int, end: int, limit: int) -> int:
    """text[start:end] 를 정규화했을 때 앞 limit 글자에 해당하는 원문 끝 위치."""
    if len(A._norm(text[start:end])) <= limit:
        return end
    low, high = start, end
    while low < high:                                   # 정규화 길이가 limit 이상이 되는 가장 짧은 끝
        mid = (low + high) // 2
        if len(A._norm(text[start:mid])) >= limit:
            high = mid
        else:
            low = mid + 1
    return low


class Mapper:
    """고른 문장(등록 조각 + 문장 글) → 원문 구간들."""

    def __init__(self, raw: dict[str, str], lines: dict[str, list[tuple[int, int]]], catalog: dict):
        self.raw, self.lines, self.catalog = raw, lines, catalog
        self.unmapped = 0

    def path_of(self, member: dict, source: str, paths: dict[str, str]) -> str:
        return paths[member["document_id"]] if source == "current" else member["source"]

    def sentence(self, member: dict, text: str, source: str, paths: dict[str, str], count: bool = True) -> list[dict]:
        path = self.path_of(member, source, paths)
        span = PH.line_span(member)
        if span is None:
            self.unmapped += count
            return []
        table, raw = self.lines[path], self.raw[path]
        seg_start, seg_end = table[span[0] - 1][0], table[span[1] - 1][1]
        segment, ptext = raw[seg_start:seg_end], member["text"]
        located = None
        for start, end in A.sentence_spans(ptext) or [(0, len(ptext))]:
            norm = A._norm(ptext[start:end])
            if norm[:A.MAX_SENTENCE_CHARS] == text:
                located = (start, _cut(ptext, start, end, A.MAX_SENTENCE_CHARS), len(norm) > A.MAX_SENTENCE_CHARS)
                break
        if located is None:
            self.unmapped += count
            return []
        start, end, truncated = located
        sha = self.catalog["files"][path]["sha256"]
        if member.get("piece") == "table_row":
            return self._row(member, ptext, end, truncated, path, sha, span)
        piece = ptext[start:end]
        found = segment.find(piece)
        if found >= 0:
            return [{"path": path, "sha256": sha, "start": seg_start + found, "end": seg_start + found + len(piece)}]
        # 글자가 다르다(링크 이름 변환 등) — 조각 글과 원문을 맞춰 시작 · 끝을 옮긴다
        blocks = difflib.SequenceMatcher(None, ptext, segment, autojunk=False).get_matching_blocks()

        def to_raw(index: int, last: bool) -> int | None:
            for a, b, size in blocks:
                if size and a <= index < a + size or (last and size and a < index <= a + size):
                    return b + (index - a)
            return None
        left, right = to_raw(start, False), to_raw(end, True)
        if left is None or right is None or right <= left:
            self.unmapped += count
            return []
        return [{"path": path, "sha256": sha, "start": seg_start + left, "end": seg_start + right}]

    def _row(self, member, ptext, end, truncated, path, sha, span) -> list[dict]:
        """표 행 — 그 원문 줄(잘렸으면 들어간 칸까지) + 행 글에 열 이름이 다 있으면 머리행 줄."""
        table, lines = self.lines[path], self.raw[path].split("\n")
        hits = []
        top = span[0]
        while top > 1 and lines[top - 2].lstrip().startswith("|"):
            top -= 1
        names = [c.strip() for c in lines[top - 1].strip().strip("|").split("|")]
        if top < span[0] and any(names) and all(n in member["text"] for n in names if n):
            hits.append({"path": path, "sha256": sha, "start": table[top - 1][0], "end": table[top - 1][1]})
        row_start, row_end = table[span[0] - 1][0], table[span[1] - 1][1]
        if truncated:
            kept = ptext[:end].count(" · ") + 1                # 잘린 행 글에 들어간 칸 수(마지막 칸은 일부일 수 있다)
            line = self.raw[path][row_start:row_end]
            bars = [i for i, ch in enumerate(line) if ch == "|"]
            if len(bars) > kept:
                row_end = row_start + bars[min(kept, len(bars) - 1)]
        hits.append({"path": path, "sha256": sha, "start": row_start, "end": row_end})
        return hits


class CrossEncoder:
    """ONNX 교차 인코더 — (질문, 문장) 쌍의 관련도 점수. 같은 쌍은 한 번만 계산한다."""

    def __init__(self, directory: Path, threads: int = 0):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        if threads:
            options.intra_op_num_threads = threads
        model = directory / "model_quantized.onnx"
        self.signature = f"{directory.name}:{hashlib.sha256(model.read_bytes()[:1 << 20]).hexdigest()[:12]}"
        self.session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")
        self.cache: dict[tuple[str, str], float] = {}

    def scores(self, query: str, texts: list[str]) -> list[float]:
        import numpy as np

        missing = list(dict.fromkeys(t for t in texts if (query, t) not in self.cache))
        for start in range(0, len(missing), 16):
            batch = missing[start:start + 16]
            enc = self.tokenizer.encode_batch([(query, t) for t in batch])
            feed = {"input_ids": np.asarray([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.asarray([e.attention_mask for e in enc], dtype=np.int64)}
            out = np.asarray(self.session.run(None, feed)[0]).reshape(-1)
            for text, value in zip(batch, out):
                self.cache[(query, text)] = float(value)
        return [self.cache[(query, t)] for t in texts]


def merge_whitespace(hits: list[dict], raw: dict[str, str]) -> list[dict]:
    """같은 원문에서 사이가 공백 · 줄바꿈뿐인 구간을 하나로 잇는다. 이웃한 두 문장을 모두 넘겼으면 그 사이 띄어쓰기도
    넘긴 것으로 본다 — 정답 인용이 「문장1. 문장2」처럼 두 문장에 걸치면 사이 공백 한 칸 때문에 미회수가 되지 않게."""
    merged: list[dict] = []
    for hit in sorted(hits, key=lambda h: (h["path"], h["start"], h["end"])):
        last = merged[-1] if merged else None
        if last and last["path"] == hit["path"] and hit["start"] <= last["end"] + 64 \
                and not raw[hit["path"]][last["end"]:hit["start"]].strip():
            last["end"] = max(last["end"], hit["end"])
            last["sids"] = sorted(set(last.get("sids", [])) | set(hit.get("sids", [])))
        else:
            merged.append({**hit, "sids": list(hit.get("sids", []))})
    return merged


class Selector:
    def __init__(self, embedder, query_encoder, reranker: CrossEncoder | None = None, rerank_pool: int = 0):
        self.embedder, self.query_encoder = embedder, query_encoder
        self.reranker, self.rerank_pool = reranker, rerank_pool

    def sims(self, candidates: list[dict], query_text: str) -> list[float]:
        vectors = self.embedder.encode([c["text"] for c in candidates])
        q_vec, = self.query_encoder([query_text])
        return [sum(a * b for a, b in zip(v, q_vec)) for v in vectors]

    def pick(self, kind: str, passages: list[dict], query_text: str, codes: list[str], n: int, prefix: str,
             loose: bool) -> list[dict]:
        if not passages or n < 1:
            return []
        if kind == "lexical":
            if loose:
                return A.lead_sentences(passages, limit=n, prefix=prefix)
            return A.sentences(passages, query_text, codes, canonical=True, limit=n, prefix=prefix)
        query = {t for t in terms(query_text) if len(t) > 2}
        lowered = [c.casefold() for c in codes]
        candidates = A._candidates(passages, query, lowered, canonical=True)
        if not candidates:
            return []
        sims = self.sims(candidates, query_text)
        if kind == "rerank":
            pool = self.fusion_order(candidates, query, lowered, sims)
            pool = pool[:self.rerank_pool] if self.rerank_pool else pool
            scored = self.reranker.scores(query_text, [candidates[i]["text"] for i in pool])
            order = [i for _, i in sorted(zip(scored, pool), key=lambda x: (-x[0], candidates[x[1]]["p"], candidates[x[1]]["s"]))]
            return A._numbered([candidates[i] for i in order[:n]], prefix)
        if kind == "semantic":
            order = sorted(range(len(candidates)), key=lambda i: (-sims[i], candidates[i]["p"], candidates[i]["s"]))
        else:                                               # fusion — 낱말 · 번호 · 의미 순위의 RRF
            order = self.fusion_order(candidates, query, lowered, sims)
        return A._numbered([candidates[i] for i in order[:n]], prefix)

    @staticmethod
    def fusion_order(candidates, query, lowered, sims) -> list[int]:
        lex = [len(query & set(terms(c["text"]))) for c in candidates]
        code = [sum(1 for x in lowered if x in c["text"].casefold()) for c in candidates]
        score = [0.0] * len(candidates)
        for values, positive_only in ((lex, True), (code, True), (sims, False)):
            ranked = sorted((i for i in range(len(candidates)) if not positive_only or values[i] > 0),
                            key=lambda i: (-values[i], candidates[i]["p"], candidates[i]["s"]))
            for rank, i in enumerate(ranked, 1):
                score[i] += 1 / (60 + rank)
        return sorted(range(len(candidates)), key=lambda i: (-score[i], candidates[i]["p"], candidates[i]["s"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", default="dev")
    parser.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
    parser.add_argument("--dataset-root", type=Path, default=REPO / "datasets/automotive-rfq")
    parser.add_argument("--preset", choices=sorted(PRESETS), default="common")
    parser.add_argument("--params", default="{}", help="프리셋 위에 덮을 검색 파라미터(JSON, /qa/retrieve 의 params 꼴)")
    parser.add_argument("--selectors", default=",".join(SELECTORS))
    parser.add_argument("--out", type=Path, required=True, help="결과 폴더")
    parser.add_argument("--work", type=Path, default=REPO / "artifacts/b-retrieval/work")
    parser.add_argument("--reranker", type=Path, default=REPO / "artifacts/models/ko-reranker-onnx",
                        help="export_reranker.py 결과 폴더(model_quantized.onnx · tokenizer.json)")
    parser.add_argument("--rerank-pool", type=int, default=0, help="fusion 상위 N개만 다시 매김(0 = 후보 전부)")
    parser.add_argument("--chunk-rerank", default="", help="혼합 질문의 검색 조각을 교차 인코더로 다시 매겨 남길 수 'H,R'(예: 3,12)")
    parser.add_argument("--chunk-rerank-mode", choices=("ce", "rrf"), default="ce")
    parser.add_argument("--mixed-queries", choices=("single", "separate", "decompose"), default="single")
    parser.add_argument("--case-route", action="store_true",
                        help="사례 번호가 없는 질문에 과거 사례 자동 선택(citation_caseroute, 실험 1 의 9회차 규칙)")
    parser.add_argument("--focus-filtered", action="store_true",
                        help="사례 우선으로 찾은 과거 조각도 관련성 필터에 건다 — 제품이 면제하기 전(6-5 동결 설정 · 기록 #34)을 "
                             "다시 잴 때")
    parser.add_argument("--mixed-focus-k", type=int, default=0,
                        help="혼합 질문이 과거 사례를 지목하면 그 사례 조각을 N 개까지(나머지는 기본 자리, 기록 #33)")
    args = parser.parse_args(argv)
    selectors = [s for s in args.selectors.split(",") if s]
    chunk_keep = tuple(int(x) for x in args.chunk_rerank.split(",")) if args.chunk_rerank else None
    if set(selectors) - set(SELECTORS):
        parser.error(f"선택기는 {', '.join(SELECTORS)} 중에서")

    directory = args.data_root / args.split
    catalog = json.loads((directory / "corpus.json").read_text(encoding="utf-8"))
    questions = [json.loads(line) for line in (directory / "questions.jsonl").read_text(encoding="utf-8").splitlines()
                 if line.strip()]
    preset = PRESETS[args.preset]
    settings = merge(merge(load_settings(), preset["params"], source=f"preset {args.preset}"),
                     json.loads(args.params), source="--params")
    budget = {"history": (settings.history.top_k, 0), "rfq": (0, settings.rfq.top_k),
              "both": (settings.both_history_top_k, settings.both_rfq_top_k)}
    limit = settings.max_sentences

    raw, lines = {}, {}

    def text_of(path: str) -> bytes:
        content = (args.dataset_root / path).read_bytes()
        if hashlib.sha256(content).hexdigest() != catalog["files"][path]["sha256"]:
            raise SystemExit(f"원문이 카탈로그와 다르다: {path}")
        raw[path] = content.decode("utf-8")
        lines[path] = PH.line_table(raw[path])
        return content

    args.work.mkdir(parents=True, exist_ok=True)
    stamp = hashlib.sha256(json.dumps([sorted(catalog["files"].items()), sorted({q["case"] for q in questions}),
                                       sorted(HistoryRecord.model_fields)], ensure_ascii=False).encode()).hexdigest()[:12]
    index_path = args.work / f"history-{args.split}-{stamp}.sqlite3"
    fresh = not index_path.exists()
    index = HistoryIndex(index_path)
    embedder = PH.CachedEmbedder(index._model(), args.work / "vectors.sqlite3")
    index = HistoryIndex(index_path, embedder=embedder)
    if args.case_route:
        from citation_caseroute import CaseRoutingIndex
        index = CaseRoutingIndex(index, args.dataset_root)
    vectors = VectorCache(args.work / "vectors.sqlite3", index._model())
    sentence_cache = VectorCache(args.work / "sentence-vectors.sqlite3", embedder.base)
    reranker = CrossEncoder(args.reranker) if "rerank" in selectors or chunk_keep else None
    selector = Selector(type("E", (), {"encode": lambda self, t: sentence_cache.encode(list(t))[0]})(),
                        lambda texts: embedder.base.encode(texts, query=True), reranker, args.rerank_pool)

    started = time.monotonic()
    rfq_sources = {}
    for case in sorted({q["case"] for q in questions}):
        allowed = catalog["cases"][case]
        records = []
        for path in allowed["history"]:
            content = text_of(path)
            parts = Path(path).parts
            past = parts[1] if parts[0] == "histories" and len(parts) > 2 else ""
            metadata = {"source": path, "doc_id": path, "revision": "1", "available_at": PH.EARLY, "case_id": past,
                        "kind": "historical_reply" if past else "company_document"}
            try:
                records.extend(_file_records(content, metadata))
            except ValueError:
                pass
        if fresh:
            index.register(PH.COMPANY, case, records)
        loaded, originals = [], {}
        for number, path in enumerate(allowed["current"]):
            originals[f"F{number}"] = text_of(path)
            item = load_upload(UploadFile(f"F{number}", Path(path).name, "markdown", originals[f"F{number}"]))
            if item.status == "processed":
                loaded.append(item)
        rfq_sources[case] = (upload_sources(loaded, originals), {f"F{n}": p for n, p in enumerate(allowed["current"])})
    indexing = time.monotonic() - started

    mapper = Mapper(raw, lines, catalog)

    def chunk_spans(chunk, source, paths):
        """검색 조각 하나가 전달한 원문 구간들 — product_hits.spans_of 와 같은 규칙(이어진 줄은 한 구간, 표 행이
        열 이름을 모두 담으면 머리행 줄도 전달한 것으로 본다)."""
        member = chunk["members"][0]
        path = mapper.path_of(member, source, paths)
        table, text = lines[path], raw[path].split("\n")
        covered: set[int] = set()
        for member in chunk["members"]:
            span = PH.line_span(member)
            if span is None:
                continue
            covered |= set(range(span[0], span[1] + 1))
            if member.get("piece") != "table_row":
                continue
            top = span[0]
            while top > 1 and text[top - 2].lstrip().startswith("|"):
                top -= 1
            names = [cell.strip() for cell in text[top - 1].strip().strip("|").split("|")]
            if top < span[0] and top not in covered and any(names) and all(n in member["text"] for n in names if n):
                covered.add(top)
        if not covered:
            return []
        ordered = sorted(covered)
        groups = [[ordered[0], ordered[0]]]
        for number in ordered[1:]:
            between = text[groups[-1][1]:number - 1]
            if all(not line.strip() or PH._RULE.fullmatch(line) for line in between):
                groups[-1][1] = number
            else:
                groups.append([number, number])
        return [{"path": path, "sha256": catalog["files"][path]["sha256"], "start": table[a - 1][0],
                 "end": table[b - 1][1]} for a, b in groups if table[b - 1][1] > table[a - 1][0]]

    outputs = {"stage1": [], "stage2": [], **{f"stage3-{s}": [] for s in selectors}}
    per_question, candidate_rows, timing = [], [], {s: [] for s in ["search", "chunk_rerank", *selectors]}

    def rerank_chunks(query_text: str, hits: list[dict], keep: int) -> list[dict]:
        """검색 조각을 교차 인코더로 다시 매겨 keep 개(ce: 교차 인코더 점수 차례, rrf: 검색 순위와 교차 인코더 순위의 RRF)."""
        if len(hits) <= keep or keep <= 0:
            return hits[:keep] if keep > 0 else []
        scored = reranker.scores(query_text, [h["text"] for h in hits])
        by_ce = sorted(range(len(hits)), key=lambda i: (-scored[i], i))
        if args.chunk_rerank_mode == "ce":
            order = by_ce
        else:
            rank = {i: r for r, i in enumerate(by_ce, 1)}
            order = sorted(range(len(hits)), key=lambda i: (-(1 / (60 + i + 1) + 1 / (60 + rank[i])), i))
        return [hits[i] for i in order[:keep]]
    for question in questions:
        case, scope = question["case"], PH.SCOPE[question["mode"]]
        sources, paths = rfq_sources[case]
        moment = datetime.fromisoformat(question["as_of"])
        reading = interpret(question["question"], now=moment, as_of=moment, scope=scope)
        lexical = content_terms(reading.question) | set(reading.codes)
        readings = {"history": reading, "current": reading}       # 출처별 검색어(분해하지 않으면 원 질문)
        if scope == "both" and args.mixed_queries == "decompose":
            past_part, current_part = split_question(question["question"])
            if past_part != question["question"]:
                readings = {"history": interpret(past_part, now=moment, as_of=moment, scope=scope),
                            "current": interpret(current_part, now=moment, as_of=moment, scope=scope)}
        current = {"intake_id": case, "as_of": question["as_of"], "sources": sources}
        began = time.monotonic()

        def search(scope_, settings_, reading_=reading, **extra):
            lexical_ = content_terms(reading_.question) | set(reading_.codes)
            return service.retrieve(query=reading_.question, reading=reading_, lexical=lexical_, company=PH.COMPANY,
                                    division=case, index=index, scope=scope_, department=None, settings=settings_,
                                    cache=vectors, rfq=None if scope_ == "history" else current, **extra)

        if scope == "both" and (not preset["rfq_codes"] or args.mixed_queries != "single"):   # 두 검색기를 따로
            found = {"rfq": search("rfq", merge(settings, {"rfq": {"top_k": settings.both_rfq_top_k}}),
                                   readings["current"])["rfq"],
                     "history": search("history", settings, readings["history"],
                                       history_top_k=max(settings.both_history_top_k, args.mixed_focus_k))["history"]}
        else:
            found = search(scope, settings)
        timing["search"].append(time.monotonic() - began)
        want_h, want_r = budget[scope]
        history_hits, rfq_hits = found["history"][:want_h], found["rfq"][:want_r]
        if scope == "both" and args.mixed_focus_k:          # 지목한 사례의 조각은 N 개까지, 그 밖은 기본 자리 안에서만
            focused = [h for h in found["history"] if h.get("case_focus")][:args.mixed_focus_k]
            if focused:
                rest = [h for h in found["history"] if not h.get("case_focus")]
                history_hits = focused + rest[:max(0, want_h - len(focused))]
        chunk_ms = 0.0
        if chunk_keep and scope == "both":                  # 넉넉히 찾은 조각을 교차 인코더로 다시 매겨 줄인다
            began = time.monotonic()
            history_hits = rerank_chunks(reading.question, history_hits, chunk_keep[0])
            rfq_hits = rerank_chunks(reading.question, rfq_hits, chunk_keep[1])
            chunk_ms = (time.monotonic() - began) * 1000
            timing["chunk_rerank"].append(chunk_ms / 1000)
        scoped = scope != "history"

        # ② 관련성 필터 · 현재 RFQ 후보 복구 — service.ask 와 같은 순서
        if args.focus_filtered:                             # 제품이 사례 조각을 면제하기 전(#34)
            usable_h = [h for h in history_hits if h["code_match"] or h.get("salient")]
        else:
            usable_h = [h for h in history_hits if service._relevant(h)]
        usable_r = [h for h in rfq_hits if service._relevant(h)]
        loose = bool(scoped and not usable_r and rfq_hits)
        if loose:
            usable_r = rfq_hits

        def spans(hits, source):
            return [{**s, "source": source} for h in hits for s in chunk_spans(h, source, paths)]
        outputs["stage1"].append({"id": question["id"], "hits": spans(history_hits, "history") + spans(rfq_hits, "current")})
        outputs["stage2"].append({"id": question["id"], "hits": spans(usable_h, "history") + spans(usable_r, "current")})

        r_passages, h_passages = service._members(usable_r), service._members(usable_h)
        row = {"id": question["id"], "mode": question["mode"], "loose": loose, "chunks": [len(history_hits), len(rfq_hits)],
               "chunk_rerank_ms": round(chunk_ms, 1),
               "usable": [len(usable_h), len(usable_r)], "selected": {}}
        for kind in selectors:
            began = time.monotonic()
            query_text = reading.question
            rq, hq = readings["current"], readings["history"]
            if not scoped:
                chosen = [(s, "history") for s in selector.pick(kind, h_passages, query_text, reading.codes, limit, "S", False)]
            else:
                r_all = selector.pick(kind, r_passages, rq.question, rq.codes, limit, "R", loose)
                h_all = selector.pick(kind, h_passages, hq.question, hq.codes, limit, "H", False) if scope == "both" else []
                r_n = min(len(r_all), max((limit + 1) // 2, limit - len(h_all)))
                h_n = min(len(h_all), limit - r_n)
                chosen = ([(s, "current") for s in selector.pick(kind, r_passages, rq.question, rq.codes, r_n, "R", loose)]
                          + [(s, "history") for s in selector.pick(kind, h_passages, hq.question, hq.codes, h_n, "H", False)])
            timing[kind].append(time.monotonic() - began)
            row.setdefault("ms", {})[kind] = round((time.monotonic() - began) * 1000, 1)
            hits = []
            for sentence, source in chosen:
                for span in mapper.sentence(sentence["passage"], sentence["text"], source, paths):
                    if span["end"] > span["start"]:
                        hits.append({**span, "source": source, "sids": [sentence["id"]]})
            outputs[f"stage3-{kind}"].append({"id": question["id"], "hits": merge_whitespace(hits, raw)})
            row["selected"][kind] = [{"id": s["id"], "source": src, "text": s["text"],
                                      "eid": s["passage"]["evidence_id"]} for s, src in chosen]
            if kind == "lexical":
                row["allocated"] = {"current": sum(src == "current" for _, src in chosen),
                                    "history": sum(src == "history" for _, src in chosen)}
        # 후보 문장 전체 — 잃은 까닭 분류 · 라우터 신호 · 리랭커 입력(실험 3 · 5)
        candidates_row = {"id": question["id"], "loose": loose, "codes": reading.codes, "sources": {}}
        if readings["history"] is not reading:
            candidates_row["queries"] = {src: {"question": r.question, "codes": r.codes} for src, r in readings.items()}
            row["queries"] = candidates_row["queries"]
        for source, passages in (("current", r_passages), ("history", h_passages)):
            src_reading = readings[source] if scope == "both" else reading
            query = {t for t in terms(src_reading.question) if len(t) > 2}
            lowered = [c.casefold() for c in src_reading.codes]
            cands = A._candidates(passages, query, lowered, canonical=True) if passages else []
            sims = selector.sims(cands, src_reading.question) if cands else []
            rows = []
            for c, sim in zip(cands, sims):
                matched = query & set(terms(c["text"]))
                plain = {t for t in matched if not any(t in x or x in t for x in lowered)}
                rows.append({"p": c["p"], "s": c["s"], "eid": c["passage"]["evidence_id"], "text": c["text"],
                             "truncated": len(c["text"]) >= A.MAX_SENTENCE_CHARS,      # 240자에서 잘린 문장
                             "lex": c["score"], "plain": len(plain),
                             "code": sum(1 for x in lowered if x in c["text"].casefold()), "sim": round(sim, 4),
                             "rr": (round(reranker.cache[(src_reading.question, c["text"])], 3)
                                    if reranker and (src_reading.question, c["text"]) in reranker.cache else None),
                             "spans": [[h["path"], h["start"], h["end"]]
                                       for h in mapper.sentence(c["passage"], c["text"], source, paths, count=False)]})
            if rows:
                candidates_row["sources"][source] = rows
        # 라우터 신호(선택 시점에 볼 수 있는 값만) — 낱말 점수 분포 · 같은 번호에만 걸린 후보
        signals = {}
        for source, rows in candidates_row["sources"].items():
            n = row.get("allocated", {}).get(source, 0)
            ranked = sorted((r["lex"] for r in rows), reverse=True)
            top = ranked + [0, 0]
            signals[source] = {"candidates": len(rows), "n": n, "max_lex": top[0], "gap12": top[0] - top[1],
                               "cutoff_tie": bool(n and len(ranked) > n and ranked[n - 1] == ranked[n] and ranked[n] > 0),
                               "positive": sum(1 for x in ranked if x > 0),
                               "code_only": sum(1 for r in rows if r["code"] and not r["plain"])}
        row["signals"] = signals
        # 제품의 답 관계 점검(service.ask)에 쓰는 값 — 질문의 드문 낱말 · 번호가 근거에 닿았는가, 지목한 사례의 조각 구간
        candidates_row["gate"] = {
            "salient": sorted({t for h in [*usable_h, *usable_r] for t in h.get("salient", [])}),
            "codes": list(reading.codes),
            "anchored": any(h.get("salient") or set(h["code_match"]) & set(reading.codes) for h in [*usable_r, *usable_h]),
            "focused": [[s["path"], s["start"], s["end"]] for h in usable_h if h.get("case_focus")
                        for s in chunk_spans(h, "history", paths)]}
        candidate_rows.append(candidates_row)
        per_question.append(row)

    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in outputs.items():
        (args.out / f"{name}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                                                encoding="utf-8")
    (args.out / "candidates.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in candidate_rows),
                                               encoding="utf-8")
    (args.out / "questions.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in per_question),
                                              encoding="utf-8")

    def ms(values):
        ordered = sorted(values)
        return {"p50": round(statistics.median(ordered) * 1000, 1),
                "p95": round(ordered[max(0, int(len(ordered) * 0.95) - 1)] * 1000, 1)} if ordered else {}
    commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    meta = {"split": args.split, "preset": args.preset, "params": json.loads(args.params), "settings": settings.describe(),
            "rfq_codes_in_mixed": preset["rfq_codes"], "max_sentences": limit, "selectors": selectors,
            "commit": commit.stdout.strip(), "embedding": index._model().signature,
            "reranker": reranker.signature if reranker else None, "rerank_pool": args.rerank_pool,
            "chunk_rerank": {"keep": chunk_keep, "mode": args.chunk_rerank_mode} if chunk_keep else None,
            "mixed_queries": args.mixed_queries,
            "focus_filtered": args.focus_filtered, "mixed_focus_k": args.mixed_focus_k,
            "case_route": {"routed": sum(1 for t in index.trace if t["selected"]), "tried": len(index.trace)}
            if args.case_route else None,
            "decomposed": sum(1 for r in per_question if r.get("queries")), "index_seconds": round(indexing, 1),
            "index_reused": not fresh, "latency_ms": {k: ms(v) for k, v in timing.items()},
            "loose_questions": sum(r["loose"] for r in per_question), "unmapped_sentences": mapper.unmapped,
            "characters": {name: sum(h["end"] - h["start"] for r in rows for h in r["hits"]) for name, rows in outputs.items()},
            "max_hits": {name: max((len(r["hits"]) for r in rows), default=0) for name, rows in outputs.items()}}
    (args.out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("preset", "loose_questions", "unmapped_sentences", "characters", "max_hits",
                                           "latency_ms")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
