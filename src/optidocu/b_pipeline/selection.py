"""로컬 모델로 근거 문장을 골라 문단·표의 이웃 문맥과 함께 예산 안에 넣는다."""
from __future__ import annotations

import os
import re
from collections import defaultdict
from functools import lru_cache
from itertools import zip_longest
from pathlib import Path

from optidocu.a_pipeline.retrieval import identifiers, terms
from optidocu.b_pipeline import answer as A


class CrossEncoder:
    def __init__(self, directory: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(directory / "model_quantized.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")

    def scores(self, query: str, texts: list[str]) -> list[float]:
        import numpy as np

        pairs = self.tokenizer.encode_batch([(query, text) for text in texts])
        feed = {"input_ids": np.asarray([p.ids for p in pairs], dtype=np.int64),
                "attention_mask": np.asarray([p.attention_mask for p in pairs], dtype=np.int64)}
        return self.session.run(None, feed)[0].reshape(-1).tolist()


@lru_cache(maxsize=2)
def _load(directory: Path) -> CrossEncoder:
    return CrossEncoder(directory)


def local_selector(requested: str):
    if requested != "rerank12":
        return requested, None, None
    root = Path(os.getenv("OPTIDOCU_REPOSITORY_ROOT") or Path(__file__).resolve().parents[3])
    directory = Path(os.getenv("OPTIDOCU_QA_RERANKER_DIR") or root / "artifacts/models/ko-reranker-onnx")
    if not all((directory / name).is_file() for name in ("model_quantized.onnx", "tokenizer.json")):
        return "fusion", None, "local_reranker_missing"
    try:
        reranker = _load(directory)
    except ModuleNotFoundError as exc:
        if exc.name not in {"onnxruntime", "tokenizers"}:
            raise
        return "fusion", None, "local_reranker_runtime_missing"
    return "rerank12", reranker, None


def _rank(candidates, query, codes, vectors, reranker):
    """낱말·번호·E5 순위의 RRF(60). v2는 그 상위 12개만 교차 인코더로 재정렬한다."""
    if not candidates:
        return []
    tokens = {term for term in terms(query) if len(term) > 2}
    texts = [row["text"] for row in candidates]
    embeddings, _ = vectors.encode(texts)
    query_vector, = vectors.embedder.encode([query], query=True)
    similarities = [sum(a * b for a, b in zip(vector, query_vector)) for vector in embeddings]
    overlap = [len(tokens.intersection(terms(text))) for text in texts]
    hits = [sum(code in text.casefold() for code in codes) for text in texts]
    scores = [0.0] * len(texts)
    # 입력은 이미 문서·문장 차례이므로 동점이면 앞 후보가 먼저다.
    for values, positives_only in ((overlap, True), (hits, True), (similarities, False)):
        ranks = sorted(range(len(texts)), key=values.__getitem__, reverse=True)
        for rank, i in enumerate(ranks, 1):
            if positives_only and values[i] <= 0:
                break
            scores[i] += 1 / (60 + rank)
    order = sorted(range(len(texts)), key=scores.__getitem__, reverse=True)
    if reranker:
        pool = order[:12]
        relevance = dict(zip(pool, reranker.scores(query, [texts[i] for i in pool]), strict=True))
        order[:len(pool)] = sorted(pool, key=lambda i: (-relevance[i], i))
    return [candidates[i] for i in order]


_CONDITION = re.compile(r"아니|않|없|제외|별도|단[,\s]|다만|확약|희망|전망|예정|미정|조건|전제|보류|이내|이상|이하|초과|미만|한정|경우|불가|금지")
_ANAPHORA = re.compile(r"^(?:이는|이|그|해당|위|상기|동|본|이때|이 경우|그 경우)[\s,]")
_UNIT = re.compile(r"\d\s*(?:mm|μm|um|cm|m|kg|g|개|상자|박스|로트|장|회|일|주|개월|시간|분|원|%|EA|ea|pcs)")


def _display_context(core, neighbours):
    context = []
    for row in neighbours:
        same_piece = row["p"] == core["p"]
        before = row["s"] < core["s"] if same_piece else _row_location(row)[1] < _row_location(core)[1]
        needed = False
        if core["passage"].get("piece") != "table_row":
            if before:
                needed = bool(_ANAPHORA.match(core["text"])
                              or (not identifiers(core["text"]) and identifiers(row["text"]))
                              or (re.search(r"\d", core["text"]) and not _UNIT.search(core["text"]) and _UNIT.search(row["text"])))
            else:
                needed = bool(_CONDITION.search(row["text"]))
        context.append({"text": row["text"], "place": row["passage"].get("place", ""),
                        "before": before, "needed": needed})
    return context


def _row_location(candidate):
    passage = candidate["passage"]
    if passage.get("piece") != "table_row":
        return None
    document = (passage.get("document_id"), passage.get("doc_id"), passage.get("case_id"),
                passage.get("source"), passage.get("revision"))
    for origin in passage.get("origins", []):
        if origin.get("kind") == "cells" and (m := re.fullmatch(r"([A-Z]+)(\d+)(?::([A-Z]+)\2)?", origin.get("cells", ""))):
            return (*document, "cells", origin.get("sheet"), m[1], m[3] or m[1]), int(m[2])
        if origin.get("kind") == "table" and isinstance(origin.get("row"), int):
            return (*document, "table", origin.get("table")), origin["row"]
    locator = passage.get("locator") or ""
    match = re.match(r"^L(\d+)(?:-L?\d+)?(?:\s|$)", locator)
    return (document, int(match[1])) if match else None


def _neighbours(rows):
    pieces, table_rows = defaultdict(list), {}
    for row in rows:
        pieces[row["p"]].append(row)
        if (key := _row_location(row)) is not None:
            table_rows[key] = row
    result = {}
    for piece in pieces.values():
        for i, row in enumerate(piece):
            adjacent = piece[max(0, i - 1):i] + piece[i + 1:i + 2]
            if (key := _row_location(row)) is not None:
                document, line = key
                adjacent += [table_rows[(document, n)] for n in (line - 1, line + 1) if (document, n) in table_rows]
            result[row["p"], row["s"]] = adjacent
    return result


def choose(*, passages, queries, scope, settings, vectors, reranker, canonical, selector, loose, text_size=len):
    """출처별 순위에서 핵심 문장을 고르고, 남은 글자 예산에 같은 검색 후보의 이웃만 더한다."""
    candidates, rankings = {}, {}
    limit = settings.mixed_seats if scope == "both" else settings.max_sentences
    for source, members in passages.items():
        query, codes = queries[source]
        tokens = {term for term in terms(query) if len(term) > 2}
        rows = A._candidates(members, tokens, codes, canonical)
        candidates[source] = rows
        if selector == "lexical":
            if source == "rfq" and loose:
                ranked = sorted(rows, key=lambda row: (row["s"], row["p"]))
            else:
                ranked = sorted((r for r in rows if r["score"] > 0), key=lambda r: -r["score"])
                ranked += [r for r in rows if not r["score"] and not r["s"]][:3]
            rankings[source] = ranked
        else:
            rankings[source] = _rank(rows, query, codes, vectors, reranker)
    current, history = rankings["rfq"], rankings["history"]
    r_n = min(len(current), max((limit + 1) // 2, limit - len(history)))
    ordered = [(source, row) for pair in zip_longest(current[:r_n], history[:limit - r_n])
               for source, row in zip(("rfq", "history"), pair) if row is not None]
    selected = {"rfq": {}, "history": {}}
    remaining = settings.budget_chars

    def add(source, row):
        nonlocal remaining
        key = (row["p"], row["s"])
        size = text_size(row["text"])
        if key in selected[source] or size > remaining:
            return False
        selected[source][key] = row
        remaining -= size
        return True

    cores = [(source, row) for source, row in ordered if add(source, row)]
    if selector != "lexical":
        neighbours = {source: _neighbours(rows) for source, rows in candidates.items()}
        for source, row in cores:
            for extra in neighbours[source][row["p"], row["s"]]:
                add(source, extra)
    def numbered(source, prefix):
        ordered_rows = sorted(selected[source].values(), key=lambda row: (row["p"], row["s"]))
        numbered_rows = A._numbered(ordered_rows, prefix)
        if selector != "lexical":
            for output, row in zip(numbered_rows, ordered_rows):
                adjacent = [r for r in neighbours[source][row["p"], row["s"]] if (r["p"], r["s"]) in selected[source]]
                output["context"] = _display_context(row, adjacent)
        return numbered_rows

    return numbered("rfq", "R"), numbered("history", "S" if scope == "history" else "H")
