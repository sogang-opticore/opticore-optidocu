"""실험 6 · 답 검증(verify) 완화안 — 제품 answer.verify 와 같은 흐름에서 근거 쪽 대조만 바꿔 본다(시뮬레이션용).

- question: 질문에 나온 수치 · 번호(품번 · 날짜)는 근거로 친다
- group: 인용한 문장만이 아니라 같은 출처(R / H / S)로 함께 넘긴 문장 전체에서 찾는다
- loose: 근거 쪽 수치를 넓게 찾는다 — 답의 수치가 근거 원문에 앞뒤 다른 숫자 없이 들어 있으면 인정한다.
  제품 numbers 는 「영문 + 숫자」를 식별자로 보고 지우는데, 띄어쓰기 없는 기록(「PK50분」 「S1왕복40,000원」)에서는 값까지
  지워지고, 「격리0.15:56」은 0.15 하나로 읽힌다. 답 쪽 수치 뽑기와 번호 검사는 제품 그대로 둔다.
"""
from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from optidocu.a_pipeline.retrieval import identifiers  # noqa: E402
from optidocu.b_pipeline import answer as A  # noqa: E402


def loose_support(number: str, evidence: str) -> bool:
    text = unicodedata.normalize("NFKC", evidence).replace(",", "")
    whole, _, fraction = number.partition(".")
    pattern = re.escape(whole) + (r"\.?" + re.escape(fraction) + "0*" if fraction else r"(?:\.0+)?")
    return bool(re.search(rf"(?<![\d.]){pattern}(?!\d)", text)) or bool(re.search(rf"(?<!\d)0*{pattern}(?!\d)", text))


def verify(findings, provided: dict, *, question: str = "", modes: frozenset = frozenset()):
    """answer.verify 와 같은 흐름(없는 근거 번호 → 수치 → 번호). 「인용 보정」(빠진 수치를 가진 다른 문장이 하나면 보탬)도 같다."""
    kept, dropped = [], []
    groups = {}
    for sid, row in provided.items():
        groups.setdefault(sid[:1], []).append(row["text"])
    for finding in findings:
        ids = list(dict.fromkeys(i.strip() for i in finding.sentence_ids))
        text = finding.text.strip()
        if not text or not ids or any(i not in provided for i in ids):
            dropped.append({"text": text, "reason": "없는 근거 문장을 골랐습니다."})
            continue
        evidence = " ".join(provided[i]["text"] for i in ids)
        if "group" in modes:
            evidence = " ".join(" ".join(groups[i[:1]]) for i in dict.fromkeys(ids))
        if "question" in modes:
            evidence += " " + question
        bare = text
        for i in ids:
            passage = provided[i].get("passage", {})
            for key in ("doc_id", "case_id"):
                if passage.get(key):
                    bare = re.sub(re.escape(str(passage[key])), " ", bare, flags=re.I)
        idents = evidence + " " + " ".join(str(provided[i].get("passage", {}).get(k) or "") for i in ids for k in ("doc_id", "case_id"))

        def missing(evidence_text):
            wanted = A.numbers(bare)
            if "loose" in modes:
                return {n for n in wanted if not loose_support(n, evidence_text)}
            return wanted - A.numbers(evidence_text)
        extra = missing(evidence)
        if extra:
            if "loose" in modes:                          # 빠진 수치를 모두 가진 다른 근거 문장
                holders = [i for i, s in provided.items() if i not in ids and not (extra - {n for n in extra if loose_support(n, s["text"])})]
            else:
                holders = [i for i, s in provided.items() if i not in ids and extra <= A.numbers(s["text"])]
            if len(holders) == 1:
                ids = [*ids, holders[0]]
                evidence += " " + provided[holders[0]]["text"]
                idents += " " + provided[holders[0]]["text"]
                extra = missing(evidence)
        if extra:
            dropped.append({"text": text, "reason": "근거 문장에 없는 수치: " + ", ".join(sorted(extra))})
            continue
        unknown = [c for c in identifiers(text) if c not in idents.casefold()]
        if unknown:
            dropped.append({"text": text, "reason": "근거 문장에 없는 번호: " + ", ".join(unknown)})
            continue
        kept.append({"text": text, "sentence_ids": ids})
    return kept, dropped
