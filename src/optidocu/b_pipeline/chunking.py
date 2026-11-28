"""검색 조각 만들기 — 등록 조각(문단 · 목록 항목 · 표 행)을 크기 · 겹침 파라미터로 다시 묶는다.

등록 조각은 원문 위치(줄 · 쪽 · 셀)를 가진 가장 작은 단위다. 검색 조각은 그 조각들의 **묶음**이라, 크기 · 겹침을 바꿔도
등록 조각과 원문 위치는 그대로다 — 답의 인용은 언제나 등록 조각의 원문 위치를 가리킨다.

- 한 문서 안에서만 묶는다. 제목 경로(section)가 바뀌면 새 검색 조각을 시작한다.
- chunk_size 가 0 이면 다시 묶지 않는다(조각 하나 = 검색 조각 하나).
- chunk_overlap: 새 검색 조각을 앞 검색 조각의 끝 조각들(합쳐 overlap 글자 이하)로 시작한다. 조각 가운데를 자르지 않는다.
- table_atomic: 이어지는 표 행(같은 제목 경로 · 같은 머리행)을 표 하나로 본다. 표는 본문과 섞지 않고 한 검색 조각으로 둔다.
  table_max_chars 를 넘는 큰 표만 행 경계에서 나눈다(행마다 「열 이름: 값」으로 머리행이 붙어 있어 나눠도 뜻이 남는다).
  행 가운데에서는 어떤 경우에도 자르지 않는다.
"""
from __future__ import annotations


def _same_table(a: dict, b: dict) -> bool:
    return (a.get("kind") == b.get("kind") == "table_row" and a.get("section") == b.get("section")
            and a.get("table_header") == b.get("table_header"))


def _split_table(rows: list[int], sizes: list[int], limit: int) -> list[list[int]]:
    out, current, used = [], [], 0
    for index in rows:
        if current and used + sizes[index] > limit:
            out.append(current)
            current, used = [], 0
        current.append(index)
        used += sizes[index] + 1
    if current:
        out.append(current)
    return out


def windows(pieces: list[dict], *, size: int, overlap: int = 0, table_atomic: bool = True,
            table_max: int = 2400) -> list[list[int]]:
    """한 문서의 조각 목록(문서 차례) → 검색 조각마다 그 조각 번호 목록.

    조각은 {"text", "kind", "section", "table_header"} 를 읽는다(kind 가 table_row 가 아니면 본문으로 다룬다).
    """
    sizes = [len(p["text"]) for p in pieces]
    out: list[list[int]] = []
    current: list[int] = []
    used = 0

    def flush():
        nonlocal current, used
        if current:
            out.append(current)
        current, used = [], 0

    i = 0
    while i < len(pieces):
        piece = pieces[i]
        if table_atomic and piece.get("kind") == "table_row":
            j = i
            while j + 1 < len(pieces) and _same_table(pieces[j], pieces[j + 1]):
                j += 1
            flush()
            out.extend(_split_table(list(range(i, j + 1)), sizes, table_max))
            i = j + 1
            continue
        if size <= 0:
            flush()
            out.append([i])
            i += 1
            continue
        boundary = bool(current) and pieces[current[-1]].get("section") != piece.get("section")
        if current and (boundary or used + sizes[i] > size):
            previous = current
            flush()
            if overlap and not boundary:
                carried, total = [], 0
                for index in reversed(previous):
                    if total + sizes[index] > overlap or len(carried) + 1 >= len(previous):
                        break
                    carried.insert(0, index)
                    total += sizes[index] + 1
                # 겹친 조각 때문에 새 조각이 들어갈 자리가 없으면 겹침을 버린다(끝없이 같은 묶음이 되지 않게)
                if carried and total + sizes[i] <= size:
                    current, used = carried, total
        current.append(i)
        used += sizes[i] + 1
        i += 1
    flush()
    return out


def window_text(pieces: list[dict], members: list[int]) -> str:
    return "\n".join(pieces[i]["text"] for i in members)
