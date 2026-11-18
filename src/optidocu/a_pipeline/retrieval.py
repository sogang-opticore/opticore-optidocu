"""Offline E5 inference and rank fusion over an already isolated candidate set."""
from __future__ import annotations

import hashlib
import math
import os
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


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
            enc = self.tokenizer.encode_batch([prefix + t for t in texts[start:start + 8]])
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


def fusion(query: str, passages: list[str], similarities: list[float]) -> list[int]:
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
    scores: Counter[int] = Counter()
    for ranking in (dense, sparse):
        for rank, index in enumerate(ranking, start=1):
            scores[index] += 1 / (60 + rank)
    return sorted(dense, key=lambda i: scores[i], reverse=True)
