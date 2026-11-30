"""실험 6-3 · 사례 지목 스트레스 시험용 질문 — 질문에서 과거 사례 번호(H00) · 요청번호(REQ-…)를 지운 평가 폴더를 만든다.

    python experiments/b-retrieval/tools/citation_stress.py --out artifacts/b-retrieval/exp6/6-3/stress-data
    python experiments/b-retrieval/tools/citation_hits.py --data-root artifacts/b-retrieval/exp6/6-3/stress-data …

정답(gold.jsonl) · 문서 목록(corpus.json)은 그대로 복사하고, questions.jsonl 의 질문만 바꾼다(원문은 question_original).
「…건(REQ-…)」의 괄호 번호, 「H07에서」 「REQ-… 건의」처럼 번호와 붙은 「건 · 기록 · 사례」와 조사를 함께 지운다. 품번 · 내용 설명은 남긴다.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
ID = r"(?:REQ-[A-Z]+-\d{4}-\d{4}|(?<![A-Za-z0-9])H\d{2}(?![A-Za-z0-9]))"
PATTERNS = [re.compile(rf"\s*\(\s*{ID}\s*\)"),
            re.compile(rf"{ID}\s*(?:건|기록|사례)?\s*(?:에서는|에서|의|을|를|은|는|이|가|와|과|도)?\s*"),
            re.compile(r"\s{2,}")]


def strip_ids(text: str) -> str:
    text = PATTERNS[0].sub("", text)
    text = PATTERNS[1].sub("", text)
    return PATTERNS[2].sub(" ", text).strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--split", default="dev")
    parser.add_argument("--data-root", type=Path, default=REPO / "datasets/automotive-rfq/evaluation/b-retrieval/v1.2")
    args = parser.parse_args(argv)
    src, dst = args.data_root / args.split, args.out / args.split
    dst.mkdir(parents=True, exist_ok=True)
    for name in ("corpus.json", "gold.jsonl"):
        shutil.copy(src / name, dst / name)
    rows, changed = [], 0
    for line in (src / "questions.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        q = json.loads(line)
        new = strip_ids(q["question"])
        changed += new != q["question"]
        rows.append(json.dumps({**q, "question": new, "question_original": q["question"]}, ensure_ascii=False))
    (dst / "questions.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(json.dumps({"questions": len(rows), "changed": changed}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
