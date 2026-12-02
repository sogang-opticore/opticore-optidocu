"""과거 사례 메타데이터 — 사례 번호 없이 사례를 묘사한 질문의 사례 고르기와 사례 목록 질문(NUM5 기록 #30 · #39 · #40).

등록된 과거 문서로 사례마다 메타데이터를 만든다: 요청번호 · 고객 · 프로그램 · 품번(판)과 그 품번을 다룬 문서 · 절 · 도면 ·
수량 · 문서가 열린 달과 날짜 · 본문의 날짜(「4월 22일」) · 짧은 기호(E3 · S1 · T01) · 주제(검사 · 납기 · 소재 · 공정 · 가격)
· 작성 부서 · 문서 목록. `render` 는 이를 사람이 읽는 메타데이터 문서(Markdown)로 쓴다.

사례 고르기(`route`)는 두 단계다 — 확실할 때만 고르고, 애매하면 고르지 않아 전체에서 찾는다.
1. 사례를 묘사한 단서(품번 · 판 · 수량 · 달 · 「… 건」 앞 낱말)로 정렬. 1위가 3 이상, 2위와 2 이상 차이.
2. 1단계로 못 고르면 질문(혼합 질문은 떼어 낸 과거 쪽 부분만)의 날짜 · 짧은 기호 · 드문 낱말을 사례 본문과 맞춘다.
   그 사례에만 있는 날짜 · 드문 단서일수록 크다. 1위가 6 이상이고 2위의 1.6배 이상.
질문이 품번을 댔으면 그 품번을 다룬 사례만 본다 — 두 단계 모두, 되묻기 후보도, 과거 검색의 근거도(`eligible`).
"""
from __future__ import annotations

import math
import re
from collections import Counter

from optidocu.b_pipeline.interpret import content_terms
from optidocu.ingestion.history_views import TOPICS

MONTH = re.compile(r"(?<!\d)(1[0-2]|[1-9])\s*월")
QUANTITY = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{3,})\s*개")
GROUPED = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")
# 사례를 부르는 「… 건」 — 「조건」 「물건」의 건이 아니라 띄어 쓴 건. 앞의 낱말 몇 개만 사례 이름으로 본다
CASE_PHRASE = re.compile(r"((?:[^\s?!;]+\s+){1,6}?)건(?=에서는|에서|의|은|는|을|를|과|와|이|도|\s|$)")
PART = re.compile(r"(?<![A-Za-z0-9-])([A-Z]{1,3}-[A-Z]{2}\d{3})(?:\s*/?\s*([A-Z]\d?)(?:판)?)?(?![A-Za-z0-9])")
PROGRAM = re.compile(r"(?<![A-Za-z0-9-])PRG-[A-Z0-9]+(?:-[A-Z0-9]+)*")
DRAWING = re.compile(r"(?<![A-Za-z0-9-])DWG-[A-Z0-9-]+(?:/[A-Z0-9]+)?")
DRAWING_REV = re.compile(r"DWG-([A-Z]{1,3}-[A-Z]{2}\d{3})\s*/?\s*([A-Z]\d?)(?![A-Za-z0-9])")   # 도면 번호의 판(DWG-B-EM210/P0)
REQUEST = re.compile(r"REQ-([A-Z]+)-\d{4}-\d{4}")
DAY = re.compile(r"(?<!\d)(1[0-2]|[1-9])\s*월\s*(3[01]|[12]\d|[1-9])\s*일|(?<![\d/])(1[0-2]|[1-9])/(3[01]|[12]\d|0?[1-9])(?![\d/])"
                 r"|20\d{2}-(\d{2})-(\d{2})")
CODE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,4}\d{0,3})(?![A-Za-z0-9])")
CURRENT = re.compile(r"(?:이번|금번|현재|지금|이\s)")
THRESHOLD, MARGIN = 3.0, 2.0          # 1단계 — 품번 하나(3)는 맞아야 하고, 같은 품번의 사례끼리는 판 · 수량 · 달이 더 맞아야
CONTENT_MIN, CONTENT_RATIO = 6.0, 1.6  # 2단계 — 본문 대조는 흔한 낱말이 우연히 맞기 쉬워 더 엄격하게
COMMON_SHARE = 1 / 3                   # 2단계에서 사례의 이만큼 이상에 나오는 낱말은 단서로 치지 않는다(작업 · 계획 · 확인)


def parts(text: str) -> set[tuple[str, str]]:
    """품번과 판 — 「C-HB110 B판」 → (C-HB110, B), 「B-EM210 P0」 → (B-EM210, P0), 판이 없으면 ''."""
    return {(m.group(1), m.group(2) or "") for m in PART.finditer(text)}


def quantities(text: str) -> set[str]:
    return {q.replace(",", "") for q in QUANTITY.findall(text)}


def days(text: str) -> set[tuple[int, int]]:
    out = set()
    for m in DAY.finditer(text):
        month, day = [int(g) for g in m.groups() if g][:2]
        out.add((month, day))
    return out


def codes(text: str) -> set[str]:
    return set(CODE.findall(text))


def metadata(documents: dict[str, list[dict]], requests: dict[str, str] | None = None) -> dict[str, dict]:
    """사례마다 메타데이터 — documents[사례] = HistoryIndex.case_documents 의 문서 목록."""
    out = {}
    for case, docs in documents.items():
        text = "\n".join(d["text"] for d in docs)
        heads = "\n".join([*(d.get("target") or "" for d in docs), *(" ".join(d.get("codes") or ()) for d in docs)])
        found = Counter(REQUEST.findall(text + "\n" + heads.upper()))
        request = (requests or {}).get(case) or next(iter(re.findall(r"REQ-[A-Z]+-\d{4}-\d{4}", heads.upper())), "")
        where: dict[tuple[str, str], list[str]] = {}
        for d in docs:
            for chunk in d.get("chunks") or [{"section": "", "text": d["text"]}]:
                for part in parts(chunk["text"] + "\n" + (d.get("target") or "")):
                    place = d["doc_id"] + (f" § {chunk['section']}" if chunk.get("section") else "")
                    if place not in where.setdefault(part, []):
                        where[part].append(place)
        # 문서의 날 — 머리말의 작성 · 발행일(등록 기록의 issued), 없으면 열린 시각
        issued = [(d.get("date") or "")[:10] for d in docs]
        dated = sorted(x for x in issued if x)
        months = [int(x[5:7]) for x in dated]
        # 접수 문서(제목에 접수 · 배정/담당)가 등록돼 있으면 그 날이 접수일, 없으면 첫 문서의 날로 어림한다
        intake = sorted(day for d, day in zip(docs, issued)
                        if day and "접수" in (d.get("title") or "") and re.search("배정|담당", d.get("title") or ""))
        topics = {name: sorted({d["doc_id"] for d in docs
                                if re.search(pattern, " ".join([d.get("title") or "", *(d.get("sections") or [])]))})
                  for name, pattern in TOPICS.items()}
        # 대표 품번 — 머리말 「대상」의 품번, 없으면 머리말 번호의 품번, 그래도 없으면 본문에 가장 많이 나온 품번(지나가며
        # 언급한 다른 사례의 품번과 가른다). 판은 대상 · 본문에서 그 품번 뒤에 붙은 것
        headed = " ".join(c.upper() for d in docs for c in d.get("codes") or ())
        drawn = {}
        for part, rev in DRAWING_REV.findall("\n".join([heads.upper(), headed, text])):
            drawn.setdefault(part, rev)
        targeted = set().union(*(parts(d.get("target") or "") for d in docs)) or {
            (p, r) for p, r in parts(headed) if not headed[max(0, headed.find(p) - 4):headed.find(p)].endswith("DWG-")}
        if not targeted and where:
            top = max(len(v) for v in where.values())
            targeted = {k for k, v in where.items() if len(v) == top}
        named = {p for p, r in targeted}
        main = {(p, r) for p, r in targeted if r} | {(p, r) for p, r in where if p in named and r and not any(
            q == p and s for q, s in targeted)}
        main |= {(p, drawn.get(p, "")) for p in named if not any(q == p for q, _ in main)}
        out[case] = {
            "case": case, "request": request, "main_parts": main,
            "customer": (REQUEST.match(request).group(1) if REQUEST.match(request) else
                         (found.most_common(1)[0][0] if found else "")),
            "programs": sorted(set(PROGRAM.findall(heads + "\n" + text))),
            # 본문 · 대상의 품번에 머리말 번호로만 남은 품번(대표 품번)도 — 사례 고르기 · 되묻기가 같은 품번 목록을 본다
            "parts": set(where) | main, "part_places": where,
            "drawings": sorted(set(DRAWING.findall(heads + "\n" + text))),
            "quantities": quantities(text) | {g.replace(",", "") for g in GROUPED.findall(text)},
            "pieces": Counter(q.replace(",", "") for q in QUANTITY.findall(text)),     # 「…개」 수량(보여 주기용)
            "months": set(months),
            "first": int(intake[0][5:7]) if intake else (min(months) if months else None),
            "intake": intake[0] if intake else "",
            "period": (dated[0], dated[-1]) if dated else ("", ""),
            "days": days(text), "codes": codes(text),
            "terms": set(content_terms("\n".join([*(d.get("title") or "" for d in docs), text]))),
            "topics": {k: v for k, v in topics.items() if v},
            "departments": sorted({code for d in docs for code in re.findall(r"(?<![A-Za-z0-9])[A-Z0-9]{1,3}-[A-Z]{2,5}(?![A-Za-z0-9-])",
                                                                              d.get("department") or "")}),
            "documents": [{"doc_id": d["doc_id"], "title": d.get("title") or "", "date": day}
                          for d, day in zip(docs, issued)],
        }
    return out


def render(meta: dict) -> str:
    """사람이 읽는 메타데이터 문서(Markdown) — 대표 품번, 그리고 품번마다 어느 문서 · 절에서 다뤘는지."""
    def places(items: list[str]) -> str:
        documents = list(dict.fromkeys(x.split(" § ", 1)[0].rsplit("/", 1)[-1] for x in items))
        shown = ", ".join(documents[:5]) + (f" 외 {len(documents) - 5}건" if len(documents) > 5 else "")
        return f"문서 {len(documents)}건 · 절 {len(items)}곳 ({shown})"
    part_lines = [f"  - {p} {r}".rstrip() + f": {places(items)}" for (p, r), items in sorted(meta["part_places"].items())]
    pieces = ", ".join(f"{int(q):,}개" for q, _ in meta["pieces"].most_common(8))
    lines = [f"# 과거 사례 {meta['case']} — 메타데이터", "",
             f"- 요청번호: {meta['request'] or '—'} · 고객: {meta['customer'] or '—'}",
             f"- 대표 품번: {', '.join(f'{p} {r}'.strip() for p, r in sorted(meta['main_parts'])) or '—'}",
             f"- 프로그램: {', '.join(meta['programs']) or '—'} · 도면: {', '.join(meta['drawings']) or '—'}",
             f"- 접수일: {meta['intake'] or '— (접수 문서 없음)'} · 기간(문서의 날): {meta['period'][0] or '—'} ~ {meta['period'][1] or '—'}",
             f"- 주요 수량: {pieces or '—'}",
             f"- 주제(문서 수): {', '.join(f'{k} {len(v)}' for k, v in meta['topics'].items()) or '—'}",
             f"- 관련 부서 · 창구: {', '.join(meta['departments']) or '—'}",
             "- 품번 · 판과 다룬 문서:", *(part_lines or ["  - —"]),
             "", "| 문서 | 제목 | 문서의 날 |", "|---|---|---|",
             *[f"| {d['doc_id'].rsplit('/', 1)[-1]} | {d['title']} | {d['date']} |" for d in meta["documents"]], ""]
    return "\n".join(lines)


def cues(question: str, *, mixed: bool) -> dict:
    """질문이 사례를 묘사한 단서. 혼합 질문은 「이번 …」(현재 RFQ)과 섞이므로 「… 건」 구절 안의 단서만 쓴다."""
    # 「이번 C-CP120 건」 「현재 …건」은 지금 검토 중인 RFQ 다 — 과거 사례를 부른 구절이 아니다
    phrase = " ".join(p.strip() for p in CASE_PHRASE.findall(question) if not CURRENT.match(p.strip()))
    source = phrase if (phrase or mixed) else question
    return {"parts": parts(source), "quantities": quantities(source),
            "months": {int(m) for m in MONTH.findall(source)},
            "terms": set(content_terms(phrase)) - {t for p, _ in parts(phrase) for t in content_terms(p)}}


def _covers(cue: dict, meta: dict) -> bool:
    """질문이 댄 품번을 다룬 사례인가 — 품번을 대지 않은 질문이면 모든 사례."""
    return not cue["parts"] or bool({p for p, _ in cue["parts"]} & {p for p, _ in meta["parts"]})


def rank(cue: dict, metas: dict[str, dict]) -> list[tuple[float, str]]:
    """1단계 점수 — 품번 3 · 판까지 맞으면 2 더, 수량 3, 달(사례 첫 문서의 달 2 · 그 밖 1), 「… 건」 낱말(드문 낱말일수록 큼)."""
    df = Counter(t for m in metas.values() for t in m["terms"])
    n = max(1, len(metas))
    ranked = []
    for case, m in metas.items():
        if not _covers(cue, m):
            ranked.append((0.0, case))           # 질문이 댄 품번을 다루지 않은 사례는 고르지도 되묻지도 않는다
            continue
        names = {p for p, _ in m["parts"]}
        score = 3 * len({p for p, _ in cue["parts"] if p in names})
        score += 2 * len({(p, r) for p, r in cue["parts"] if r and (p, r) in m["parts"]})
        score += 3 * len(cue["quantities"] & m["quantities"])
        score += 2 if m["first"] in cue["months"] else (1 if cue["months"] & m["months"] else 0)
        score += sum(math.log((n + 1) / (df[t] + 0.5)) for t in cue["terms"] if t in m["terms"])
        ranked.append((round(score, 3), case))
    return sorted(ranked, key=lambda r: (-r[0], r[1]))


def rank_content(text: str, metas: dict[str, dict]) -> list[tuple[float, str]]:
    """2단계 점수 — 질문의 드문 낱말 · 짧은 기호(드문 것일수록 큼)와 날짜(그 사례에만 있으면 6, 아니면 3)를 사례 본문과 맞춘다."""
    n = max(1, len(metas))
    df_t = Counter(t for m in metas.values() for t in m["terms"])
    df_c = Counter(c for m in metas.values() for c in m["codes"])
    df_d = Counter(d for m in metas.values() for d in m["days"])
    q_terms, q_days, q_codes = set(content_terms(text)), days(text), codes(text)
    ranked = []
    for case, m in metas.items():
        score = sum(math.log((n + 1) / (df_t[t] + 0.5)) for t in q_terms
                    if t in m["terms"] and df_t[t] < n and df_t[t] <= COMMON_SHARE * n)
        score += sum(math.log((n + 1) / (df_c[c] + 0.5)) for c in q_codes if c in m["codes"] and df_c[c] < n)
        score += sum(6 if df_d[d] == 1 else 3 for d in q_days if d in m["days"])
        ranked.append((round(score, 3), case))
    return sorted(ranked, key=lambda r: (-r[0], r[1]))


def _revision_unsure(cue: dict, metas: dict[str, dict], ranked: list[tuple[float, str]]) -> bool:
    """1위가 판 일치(+2) 덕에만 2위와 MARGIN 이상 벌어졌는데, 같은 품번의 다른 사례가 판을 모르면(보이는 문서에 판이 없음)
    확정하지 않는다 — 판을 모르는 사례가 정답일 수 있다(기록 #41)."""
    revised = {(p, r) for p, r in cue["parts"] if r}
    if len(ranked) < 2 or not revised:
        return False
    top_score, top = ranked[0]
    if not revised & (metas[top]["main_parts"] | metas[top]["parts"]):
        return False
    for score, case in ranked[1:]:
        if score <= 0:
            break
        named = {p for p, _ in metas[case]["main_parts"]}
        unknown = any(p in named and not any(q == p and r for q, r in metas[case]["main_parts"]) for p, _ in revised)
        if unknown and top_score - 2 - score < MARGIN:
            return True
    return False


def route(question: str, documents: dict[str, list[dict]], *, mixed: bool = False, content: bool = True,
          metas: dict[str, dict] | None = None) -> str | None:
    """질문이 번호 없이 묘사한 과거 사례 — 확실할 때만. content 가 거짓이면(혼합 질문에서 과거 쪽을 떼어 내지 못함) 2단계는 건너뛴다.
    metas 를 주면(이미 만든 메타데이터) documents 대신 쓴다."""
    metas = metadata(documents) if metas is None else metas
    cue = cues(question, mixed=mixed)
    if cue["parts"] or cue["quantities"] or cue["terms"]:
        ranked = rank(cue, metas)
        if ranked and ranked[0][0] >= THRESHOLD and (len(ranked) < 2 or ranked[0][0] - ranked[1][0] >= MARGIN):
            return None if _revision_unsure(cue, metas, ranked) else ranked[0][1]
    if not content:
        return None
    # 본문 대조도 질문이 댄 품번을 다룬 사례끼리만 — 날짜 · 낱말만 맞는 다른 품번의 사례를 고르지 않는다(드문 정도는 전체 사례로 잰다)
    ranked = sorted(((score if _covers(cue, metas[case]) else 0.0, case) for score, case in rank_content(question, metas)),
                    key=lambda r: (-r[0], r[1]))
    if not ranked or ranked[0][0] < CONTENT_MIN:
        return None
    second = ranked[1][0] if len(ranked) > 1 else 0.0
    return ranked[0][1] if ranked[0][0] >= CONTENT_RATIO * max(second, 1e-9) else None


def eligible(question: str, metas: dict[str, dict], *, mixed: bool = False) -> set[str] | None:
    """질문이 품번을 대며 과거 사례를 묘사하면 그 품번을 다룬 사례들(하나도 없으면 빈 집합), 품번을 대지 않았으면 None.
    과거 검색은 이 밖의 사례 기록을 근거로 쓰지 않는다 — 다른 품번 사례의 기록으로 그 품번의 이력을 답하지 않게."""
    cue = cues(question, mixed=mixed)
    return {case for case, meta in metas.items() if _covers(cue, meta)} if cue["parts"] else None


def ambiguous(question: str, documents: dict[str, list[dict]], *, mixed: bool = False, content: bool = True) -> list[str]:
    """되묻기 후보 — 사례를 묘사한 단서(1단계)는 맞는데 1위와 2위가 갈리지 않고, 본문 대조(2단계)로도 못 고를 때.
    1위와 MARGIN 안의 사례가 2 ~ 4 개면 그 사례들(점수 차례), 아니면 빈 목록(확실하거나 단서가 없음)."""
    metas = metadata(documents)
    cue = cues(question, mixed=mixed)
    if not (cue["parts"] or cue["quantities"] or cue["terms"]):
        return []
    ranked = rank(cue, metas)
    if not ranked or ranked[0][0] < THRESHOLD:
        return []
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] >= MARGIN and not _revision_unsure(cue, metas, ranked):
        return []
    if route(question, documents, mixed=mixed, content=content):
        return []
    if cue["parts"]:
        # 품번을 댄 질문 — 그 품번을 다룬 사례를 점수 차례로 모두(최대 4). 보이는 문서가 적은 사례는 판 · 달이 비어
        # 점수가 낮을 수 있다. 되묻기는 사용자가 고르는 것이니 빠뜨리지 않는다
        close = [case for score, case in ranked if score >= THRESHOLD][:4]
    else:
        close = [case for score, case in ranked if score >= THRESHOLD and ranked[0][0] - score < MARGIN]
    return close if 2 <= len(close) <= 4 else []
