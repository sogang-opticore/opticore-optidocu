"""Current RFQ window retrieval and packing used in Task 5-2."""
from collections import defaultdict
from datetime import datetime
import hashlib
from itertools import chain, zip_longest
import re

from optidocu.b_pipeline.interpret import content_terms, interpret
from optidocu.b_pipeline.retrievers import _rank
from optidocu.b_pipeline.settings import RetrieverParams


def windows(text, length, overlap, preserve_rows=True):
    rows = [(row.start(), row.end()) for row in re.finditer(r"(?m)^[ \t]*\|[^\n]+", text)]

    def boundary(position, start):
        if preserve_rows:
            for left, right in rows:
                if left < position < right:
                    return left if left > start else right
        return position

    start = 0
    while start < len(text):
        end = boundary(min(start + length, len(text)), start)
        yield start, end
        if end == len(text):
            break
        start = boundary(max(start + 1, end - overlap), start)


def documents(root, catalog, case):
    result = {}
    for path in catalog["cases"][case]["current"]:
        data = (root / path).read_bytes()
        if hashlib.sha256(data).hexdigest() != catalog["files"][path]["sha256"]:
            raise ValueError(f"Catalog hash mismatch for {path}")
        result[path] = data.decode("utf-8")
    return result


def retrieve(passages_by_path, question, embedder, length, overlap, rrf, limit, preserve_rows=True):
    passages, spans = [], []
    for path, text in passages_by_path.items():
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        for start, end in windows(text, length, overlap, preserve_rows):
            passages.append(text[start:end])
            spans.append(dict(path=path, sha256=digest, start=start, end=end, source="current"))
    when = datetime.fromisoformat(question["as_of"])
    scope = "both" if question["mode"] == "mixed" else "rfq"
    reading = interpret(question["question"], now=when, as_of=when, scope=scope)
    vector, = embedder.encode([reading.question], query=True)
    params = RetrieverParams(rrf_k=rrf, sparse_weight=1.0, dense_weight=1.0, code_weight=1.0)
    ranking = _rank(reading.question, passages, embedder.encode(passages), vector, list(reading.codes),
                    params, content_terms(reading.question) | set(reading.codes), rare_ratio=1.0)
    return [dict(spans[row["index"]], chunk=rank, rank=rank) for rank, row in enumerate(ranking[:limit], 1)]


def pack(history_groups, current, budget=2400):
    """Alternate history and current; suppress duplicate current spans before truncation."""
    seen = defaultdict(list)
    sent = []
    for pair in zip_longest(history_groups, ([hit] for hit in current), fillvalue=[]):
        for hit in chain.from_iterable(pair):
            start, end = hit["start"], hit["end"]
            spans = [(start, end)]
            if hit["source"] == "current":
                previous = seen[hit["path"], hit["sha256"]]
                for left, right in previous:
                    uncovered = []
                    for a, b in spans:
                        if a < left:
                            uncovered.append((a, min(b, left)))
                        if b > right:
                            uncovered.append((max(a, right), b))
                    spans = uncovered
                previous.append((start, end))
            for left, right in spans:
                count = min(budget, right - left)
                if count:
                    sent.append(dict(hit, start=left, end=left + count))
                    budget -= count
                if not budget:
                    return sent
    return sent
