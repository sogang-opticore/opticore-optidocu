"""Replay saved DeepSeek drawing candidates through this checkout's A2 validation."""

import json
from pathlib import Path

from optidocu.a_pipeline.a2 import _extract_batch, _model_rows


class FrozenExtraction:
    def __init__(self, candidates):
        self.candidates = candidates

    def complete(self, stage, instruction, payload, schema):
        assert stage == "A2.extract"
        return schema.model_validate({"items": self.candidates})


def main():
    capture = json.loads(Path(__file__).with_name("drawing-review-dev.json").read_text())
    print("case\tcandidates\taccepted\tpending")
    for case in capture["cases"]:
        sources = {
            key: {**source, "chunk_id": key} for key, source in case["sources"].items()
        }
        candidates = case["candidates"]
        pending = []
        accepted = []
        if candidates:
            drawing = [row for row in _model_rows(sources) if row["drawing"]]
            rows = _extract_batch(FrozenExtraction(candidates), drawing, case["context"], sources, pending)
            accepted = [row for row in rows if row["kind"] == "drawing_review"]
        assert len(accepted) + len(pending) == len(candidates)
        print(f'{case["case"]}\t{len(candidates)}\t{len(accepted)}\t{len(pending)}')


if __name__ == "__main__":
    main()
