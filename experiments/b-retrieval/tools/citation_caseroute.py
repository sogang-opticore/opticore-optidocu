"""실험 6 · 과거 사례 자동 선택 — 질문이 사례 번호를 부르지 않을 때, 월 · 품번(· 판)으로 과거 사례를 하나로 좁힌다.

실험 1 의 9회차(찬영, `run_history_case_routing.py` · `run_history_two_misses.automatic_case`)와 같은 규칙이다.
- 질문에 사례 번호 · 요청번호가 없고, 제품의 사례 지목(`HistoryIndex.named_cases`)이 아무것도 못 찾았을 때만 쓴다.
- 질문에서 달(「4월」)이 하나, 품번이 하나 이상 나와야 한다. 품번 뒤의 판(「C-HB110 B판」)이 있으면 판까지 맞춘다.
- 과거 사례마다 문서 머리말의 작성 · 발행일 가운데 가장 이른 날의 달과, 「대상」 칸의 품번(· 판)을 대조한다.
- 맞는 사례가 딱 하나면 그 사례를 지목한 것으로 돌려준다. 그다음은 제품의 사례 우선 흐름 그대로다
  (그 사례에서 먼저 찾고 모자란 자리는 전체에서 채움). 둘 이상이거나 없으면 아무것도 바꾸지 않는다.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from pathlib import Path

from optidocu.a_pipeline.retrieval import identifiers
from optidocu.ingestion.header import parse_header

CASE_LABEL = re.compile(r"(?<![a-z0-9])(?:h\d{2,}|req-[a-z0-9]+-\d{4}-\d+)(?![a-z0-9])", re.I)
_MONTH = re.compile(r"(?<!\d)(?:(20\d{2})\s*년\s*)?(1[0-2]|[1-9])\s*월")
_DATE = re.compile(r"(?<!\d)20\d{2}-\d{2}-\d{2}(?!\d)")


def revision(text: str, code: str) -> set[str]:
    return {m.upper() for m in re.findall(rf"(?<![a-z0-9]){re.escape(code)}(?:\s+|/)([a-z])(?=$|[^a-z0-9])", text, flags=re.I)}


def automatic_case(query: str, records: list[dict], dataset_root: Path, cache: dict) -> tuple[str | None, list]:
    months = {(int(y) if y else None, int(m)) for y, m in _MONTH.findall(query)}
    codes = [c for c in identifiers(query) if not c.startswith("req-") and "/" not in c]
    if len(months) != 1 or not codes:
        return None, []
    year, month = next(iter(months))
    wanted = {code: revision(query, code) for code in codes}
    past = defaultdict(dict)
    for row in records:
        name, path = row.get("case_id"), row["source"]
        if name and path not in past[name] and Path(path).suffix.lower() in {".md", ".markdown"}:
            past[name][path] = row
    eligible = []
    for name, documents in sorted(past.items()):
        issue, matching = [], set()
        for path, row in documents.items():
            if path not in cache:
                cache[path] = parse_header((dataset_root / path).read_text(encoding="utf-8-sig").splitlines()).fields
            fields = cache[path]
            for key, value in fields.items():
                if "작성" in key or "발행" in key:
                    issue += [date.fromisoformat(t) for t in _DATE.findall(value)]
            target = " ".join([row.get("target", ""), *(v for k, v in fields.items() if "대상" in k)])
            target_codes = set(identifiers(target))
            for code in codes:
                if code in target_codes and (not wanted[code] or wanted[code] & revision(target, code)):
                    matching.add(code)
        first = min(issue) if issue else None
        if first and first.month == month and (year is None or first.year == year) and matching:
            eligible.append({"case": name, "earliest_issue": first.isoformat(), "matched": sorted(matching)})
    return (eligible[0]["case"], eligible) if len(eligible) == 1 else (None, eligible)


class CaseRoutingIndex:
    """HistoryIndex 를 감싼다 — named_cases 가 빈 질문에 자동 선택한 사례를 돌려준다. 나머지는 그대로 넘긴다."""

    def __init__(self, index, dataset_root: Path):
        self._index, self._root, self._cache, self.trace = index, dataset_root, {}, []

    def __getattr__(self, name):
        return getattr(self._index, name)

    def named_cases(self, company, division, question, *, as_of):
        named = self._index.named_cases(company, division, question, as_of=as_of)
        if named or CASE_LABEL.search(question):
            return named
        records = self._index.records(company, division, as_of=as_of)
        target, eligible = automatic_case(question, records, self._root, self._cache)
        self.trace.append({"question": question, "division": division, "selected": target, "eligible": eligible})
        return [target] if target else []
