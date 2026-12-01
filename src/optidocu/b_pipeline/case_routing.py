"""사례 번호 없이 과거 사례를 묘사한 질문 — 사례 메타데이터와 정렬로 그 사례를 고른다(NUM5 기록 #30 · #39).

질문은 사례를 번호 대신 「3월에 접수한 B-MP120 A 1,502개 건」 「C-HB110 B판 임시 조립검증 건」처럼 부른다. 등록된 과거
문서로 사례마다 메타데이터를 만들고(대상 품번 · 판, 본문의 품번 · 판과 수량, 문서가 열린 달, 제목 · 본문 낱말), 질문의
단서(품번 · 판 · 수량 · 달 · 「… 건」 앞 낱말)로 점수를 매겨 정렬한다. 1위가 문턱을 넘고 2위와 충분히 벌어질 때만 고른다
— 애매하면 고르지 않고 전체에서 찾는다(사례 우선을 걸지 않음).
"""
from __future__ import annotations

import math
import re
from collections import Counter

from optidocu.b_pipeline.interpret import content_terms

MONTH = re.compile(r"(?<!\d)(1[0-2]|[1-9])\s*월")
QUANTITY = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{3,})\s*개")
GROUPED = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")
# 사례를 부르는 「… 건」 — 「조건」 「물건」의 건이 아니라 띄어 쓴 건. 앞의 낱말 몇 개만 사례 이름으로 본다
CASE_PHRASE = re.compile(r"((?:[^\s?!;]+\s+){1,6}?)건(?=에서는|에서|의|은|는|을|를|과|와|이|도|\s|$)")
PART = re.compile(r"(?<![A-Za-z0-9-])([A-Z]{1,3}-[A-Z]{2}\d{3})(?:\s*/?\s*([A-Z]\d?)(?:판)?)?(?![A-Za-z0-9])")
THRESHOLD = 3.0       # 1위 점수 문턱 — 품번 하나(3)는 맞아야 한다
MARGIN = 2.0          # 1위와 2위의 차이 — 같은 품번을 다룬 사례끼리는 판 · 수량 · 달 가운데 하나가 더 맞아야 한다


def parts(text: str) -> set[tuple[str, str]]:
    """품번과 판 — 「C-HB110 B판」 → (C-HB110, B), 「B-EM210 P0」 → (B-EM210, P0), 판이 없으면 ''."""
    return {(m.group(1), m.group(2) or "") for m in PART.finditer(text)}


def quantities(text: str) -> set[str]:
    return {q.replace(",", "") for q in QUANTITY.findall(text)}


def profiles(documents: dict[str, list[dict]]) -> dict[str, dict]:
    """사례마다 메타데이터 — documents[사례] = [{"title", "target", "month", "text"}, …](등록 문서 하나에 한 줄)."""
    out = {}
    for case, docs in documents.items():
        months = [d["month"] for d in docs if d.get("month")]
        text = "\n".join(d["text"] for d in docs)
        out[case] = {
            "parts": parts("\n".join([*(d.get("target") or "" for d in docs), text])),
            "quantities": quantities(text) | {g.replace(",", "") for g in GROUPED.findall(text)},
            "months": set(months), "first": min(months) if months else None,
            "terms": set(content_terms("\n".join([*(d.get("title") or "" for d in docs), text]))),
        }
    return out


def cues(question: str, *, mixed: bool) -> dict:
    """질문이 사례를 묘사한 단서. 혼합 질문은 「이번 …」(현재 RFQ)과 섞이므로 「… 건」 구절 안의 단서만 쓴다."""
    phrase = " ".join(p.strip() for p in CASE_PHRASE.findall(question))
    source = phrase if (phrase or mixed) else question
    return {"parts": parts(source), "quantities": quantities(source),
            "months": {int(m) for m in MONTH.findall(source)},
            "terms": set(content_terms(phrase)) - {t for p, _ in parts(phrase) for t in content_terms(p)}}


def rank(cue: dict, metas: dict[str, dict]) -> list[tuple[float, str]]:
    """사례 점수 — 품번 3 · 판까지 맞으면 2 더, 수량 3, 달(사례 첫 문서의 달 2 · 그 밖 1), 「… 건」 낱말(드문 낱말일수록 큼)."""
    df = Counter(t for m in metas.values() for t in m["terms"])
    n = max(1, len(metas))
    ranked = []
    for case, m in metas.items():
        names = {p for p, _ in m["parts"]}
        score = 3 * len({p for p, _ in cue["parts"] if p in names})
        score += 2 * len({(p, r) for p, r in cue["parts"] if r and (p, r) in m["parts"]})
        score += 3 * len(cue["quantities"] & m["quantities"])
        score += 2 if m["first"] in cue["months"] else (1 if cue["months"] & m["months"] else 0)
        score += sum(math.log((n + 1) / (df[t] + 0.5)) for t in cue["terms"] if t in m["terms"])
        ranked.append((round(score, 3), case))
    return sorted(ranked, key=lambda r: (-r[0], r[1]))


def route(question: str, documents: dict[str, list[dict]], *, mixed: bool = False) -> str | None:
    cue = cues(question, mixed=mixed)
    if not (cue["parts"] or cue["quantities"] or cue["terms"]):
        return None
    ranked = rank(cue, profiles(documents))
    if not ranked or ranked[0][0] < THRESHOLD or (len(ranked) > 1 and ranked[0][0] - ranked[1][0] < MARGIN):
        return None
    return ranked[0][1]
