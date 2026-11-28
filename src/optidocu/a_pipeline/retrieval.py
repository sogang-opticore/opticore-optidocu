"""Offline E5 inference and rank fusion over an already isolated candidate set."""
from __future__ import annotations

import hashlib
import math
import os
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _prioritize_table_values(text: str) -> str:
    """Give populated RFQ rows space before blank fields and column labels."""
    lines = text.splitlines()
    if not lines or not all(line.strip().startswith("|") for line in lines if line.strip()):
        return text
    populated = []
    remaining = []
    for line in lines:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        values = cells[1:]
        if any(values) and any(char.isdigit() for char in line):
            populated.append(line)
        else:
            remaining.append(line)
    return "\n".join(populated + remaining)


class LocalE5:
    def __init__(self, directory: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model = directory / "model_quantized.onnx"
        vocab = directory / "tokenizer.json"
        self.signature = f"e5-mean-l2-v1:{_digest(model)}:{_digest(vocab)}"
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(vocab))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")

    def encode(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        import numpy as np

        prefix = "query: " if query else "passage: "
        inputs = {i.name for i in self.session.get_inputs()}
        result = []
        for start in range(0, len(texts), 8):
            batch = texts[start:start + 8]
            enc = self.tokenizer.encode_batch([prefix + text for text in batch])
            if query and any(entry.overflowing and "|" in text for entry, text in zip(enc, batch)):
                ordered = [_prioritize_table_values(text) if entry.overflowing else text
                           for entry, text in zip(enc, batch)]
                if ordered != batch:
                    enc = self.tokenizer.encode_batch([prefix + text for text in ordered])
            ids = np.asarray([e.ids for e in enc], dtype=np.int64)
            mask = np.asarray([e.attention_mask for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            hidden = self.session.run(None, feed)[0]
            weights = mask[:, :, None].astype(np.float32)
            pooled = (hidden * weights).sum(axis=1) / weights.sum(axis=1)
            vectors = pooled / np.linalg.norm(pooled, axis=1, keepdims=True)
            if vectors.shape != (len(enc), 384) or not np.isfinite(vectors).all():
                raise ValueError("Invalid E5 embedding from local ONNX model.")
            result.extend(vectors.tolist())
        return result


@lru_cache(maxsize=2)
def _load_local(directory: str) -> LocalE5:
    return LocalE5(Path(directory))


def local_embedder() -> LocalE5:
    directory = os.environ.get("OPTIDOCU_E5_DIR")
    if not directory:
        raise ValueError("Set OPTIDOCU_E5_DIR to the local multilingual E5 model directory.")
    return _load_local(directory)


def terms(text: str) -> Counter[str]:
    # Retain complete drawing/spec IDs. Hangul bigrams also match attached particles.
    tokens = Counter(re.findall(r"[^\W_]+(?:[-./_][^\W_]+)*", text.casefold()))
    for word in re.findall(r"[가-힣]{2,}", text):
        tokens.update("~" + word[i:i + 2] for i in range(len(word) - 1))
    return tokens


def identifiers(text: str, limit: int = 12) -> list[str]:
    """Item codes in an RFQ — part, drawing, spec or request numbers such as B-MP120, DWG-B-MP120/A.

    A code is Latin letters and digits joined by - . / _, starts with a letter, and has both a run of two
    or more letters and a digit. Dates and times (2025-10-01T08), row numbers (L01/L02), form numbers
    (B-03), Korean words on a date (희망10/20) and file paths are not codes. The most frequent codes
    come first; a code with a /revision suffix also yields its base number.
    """
    def is_code(token: str) -> bool:
        return (4 <= len(token) <= 40 and re.fullmatch(r"[a-z][a-z0-9]*(?:[-./_][a-z0-9]+)+", token) is not None
                and token.count("/") <= 1 and re.search(r"\d", token) is not None
                and re.search(r"[a-z]{2,}", token) is not None)

    counts: Counter[str] = Counter()
    for token in re.findall(r"[^\W_]+(?:[-./_][^\W_]+)+", text.casefold()):
        token = token.strip("./")
        if is_code(token):
            counts[token] += 1
            base = token.split("/", 1)[0]
            if base != token and is_code(base):
                counts[base] += 1
    return [code for code, _ in counts.most_common(limit)]


def contains_target(text: str, target: str) -> bool:
    """Require the complete declared target, with an identifier and token boundaries."""
    target = " ".join(unicodedata.normalize("NFKC", target).casefold().split())
    identifiers = re.findall(r"[a-z0-9]+(?:[-_./][a-z0-9]+)*", target)
    if not any(any(c.isalpha() for c in ident) and any(c.isdigit() for c in ident) for ident in identifiers):
        return False
    text = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    # A sentence-final period is punctuation; an identifier continuation such as .A is material.
    return re.search(r"(?<![a-z0-9._/-])" + re.escape(target) + r"(?![a-z0-9_/-]|\.[a-z0-9])", text) is not None


def _contains(passage: str, code: str) -> bool:
    # B-MP120 also matches inside DWG-B-MP120, but not inside B-MP1200.
    return re.search(r"(?<![a-z0-9])" + re.escape(code) + r"(?![a-z0-9])", passage) is not None


def bm25_scores(query: str, passages: list[str]) -> list[float]:
    """fusion 의 낱말 점수(BM25)와 같은 식 — 질의응답의 「근거 있음」 판정에 점수 자체를 쓴다."""
    frequencies = [terms(p) for p in passages]
    lengths = [sum(f.values()) for f in frequencies]
    average = max(sum(lengths) / len(lengths), 1) if lengths else 1
    document_frequency: Counter[str] = Counter()
    for freq in frequencies:
        document_frequency.update(freq.keys())
    query_terms = set(terms(query))
    scores = []
    for freq, length in zip(frequencies, lengths, strict=True):
        score = 0.0
        for term in query_terms.intersection(freq):
            df = document_frequency[term]
            idf = math.log1p((len(passages) - df + 0.5) / (df + 0.5))
            count = freq[term]
            score += idf * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * length / average))
        scores.append(score)
    return scores


def fusion(query: str, passages: list[str], similarities: list[float], codes: list[str] | tuple = (), *,
           rrf_k: int = 60, weights: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> list[int]:
    """Reciprocal rank fusion of the dense, sparse and item-code rankings.

    rrf_k is the RRF constant and weights scale the (dense, sparse, code) rankings. The defaults are the
    values every existing caller has always used, so rankings change only when a caller passes others.
    """
    if rrf_k < 1 or len(weights) != 3 or any(w < 0 for w in weights):
        raise ValueError("RRF needs a positive constant and three non-negative weights.")
    frequencies = [terms(p) for p in passages]
    lengths = [sum(f.values()) for f in frequencies]
    average = max(sum(lengths) / len(lengths), 1)
    document_frequency: Counter[str] = Counter()
    for freq in frequencies:
        document_frequency.update(freq.keys())
    query_terms = set(terms(query))
    sparse_scores = []
    for freq, length in zip(frequencies, lengths, strict=True):
        score = 0.0
        for term in query_terms.intersection(freq):
            df = document_frequency[term]
            idf = math.log1p((len(passages) - df + 0.5) / (df + 0.5))
            count = freq[term]
            score += idf * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * length / average))
        sparse_scores.append(score)
    dense = sorted(range(len(passages)), key=similarities.__getitem__, reverse=True)
    sparse = sorted((i for i, s in enumerate(sparse_scores) if s > 0),
                    key=sparse_scores.__getitem__, reverse=True)
    rankings = [dense, sparse]
    if codes:
        # A third ranking for item codes of the RFQ itself, so a long question does not bury a
        # same-part precedent. Rarer codes (a part number) weigh more than common ones (a spec).
        lowered = [p.casefold() for p in passages]
        present = {code: [i for i, p in enumerate(lowered) if _contains(p, code)] for code in codes}
        code_scores: Counter[int] = Counter()
        for rows in present.values():
            for i in rows:
                code_scores[i] += math.log1p(len(passages) / len(rows))
        rankings.append(sorted(code_scores, key=code_scores.__getitem__, reverse=True))
    scores: Counter[int] = Counter()
    for ranking, weight in zip(rankings, weights):
        for rank, index in enumerate(ranking, start=1):
            scores[index] += weight / (rrf_k + rank)
    return sorted(dense, key=lambda i: scores[i], reverse=True)
