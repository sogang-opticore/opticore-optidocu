"""PR #29 리뷰 — 품번이 여럿인 문서의 세 경우(품번별 표 · 공통 문장 · 머리말에만 품번)에서 제품의 답과 인용을 견준다.
가상 문서를 실제 등록 경로(_file_records)로 등록하고 제품 ask() 를 DeepSeek 로 돌린다(같은 호출은 캐시)."""
import json, sys
from datetime import datetime, timezone
from pathlib import Path
import product_dev as PD
import product_hits as ph
from optidocu.a_pipeline.history import HistoryIndex
from optidocu.a_pipeline.history_sources import _file_records
from optidocu.a_pipeline.retrieval import local_embedder
from optidocu.b_pipeline import service
from optidocu.b_pipeline.settings import load_settings
from optidocu.b_pipeline.vectors import VectorCache

name, out = sys.argv[1], Path(sys.argv[2])
WORK = Path(sys.argv[3])
HEAD = """# 포장 사양 검토

서식번호: P-03 · 서식개정: 1.0

| 항목 | 내용 |
| --- | --- |
| 문서번호 | H31-PK |
| 개정 | 1.0 |
| 작성·발행 | 2025-06-10T10:00:00+09:00 |
| 작성·확인 역할 | PK-LEAD |
| 열람 가능 | 2025-06-10T10:00:00+09:00 |
| 문서상태 | 발행 |
| 요청번호·개정 | REQ-C-2025-0031 / 01 |
| 요청행·대상 | {target} |

## 포장 검토
"""
TAIL = "\n라벨은 상자 측면에 붙이고, 부분상자는 잔량을 라벨에 적는다.\n"
TWO = "L01 / C-HB110 B · L02 / C-CP120 P0 / PRG-C-H1"
OTHER = "L01 / C-HB110 B · L02 / AB-CP120 P0 / PRG-C-H1"
TABLE = """| 요청행 | 품번 | 상자당 수량 | 상자 |
| --- | --- | --- | --- |
| L01 | C-HB110 B | 50개 | BX-40 |
| L02 | C-CP120 P0 | 30개 | BX-40 |
"""
PLAIN = "상자당 50개로 BX-40 상자에 포장한다.\n"
ASK = "H31 건에서 {}는 상자당 몇 개로 포장했어?"
CASES = [  # (경우, 머리말 대상, 본문, 질문들)
    ("1-대상 품번 하나", "PRG-C-H1 / C-HB110 B", PLAIN, [ASK.format("C-HB110 B")]),
    ("2-품번별 표", TWO, TABLE, [ASK.format("C-HB110 B"), ASK.format("C-CP120 P0")]),
    ("3-공통 문장", TWO, "L01 C-HB110 B · L02 C-CP120 P0 모두 상자당 50개로 BX-40 상자에 포장한다.\n",
     [ASK.format("C-HB110 B"), ASK.format("C-CP120 P0")]),
    ("4-머리말에만 품번", TWO, PLAIN, [ASK.format("C-HB110 B"), ASK.format("C-CP120 P0")]),
    ("4-머리말에만 품번(꼴 다른 조합)", OTHER, PLAIN, [ASK.format("C-HB110 B"), ASK.format("AB-CP120 P0")]),
    ("5-품번을 대지 않은 질문", TWO, PLAIN, ["H31 건의 상자당 포장 수량은?"]),
]
NOW = datetime(2026, 11, 25, 3, 0, tzinfo=timezone.utc)
embedder = ph.CachedEmbedder(local_embedder(), WORK / "vectors.sqlite")
cache = VectorCache(WORK / "vectors.sqlite", embedder)
rows = []
for n, (variant, target, body, questions) in enumerate(CASES):
    idx = HistoryIndex(WORK / f"{name}-{n}.sqlite", embedder=embedder)
    meta = {"source": "histories/H31/packing.md", "doc_id": "histories/H31/packing.md", "revision": "1", "case_id": "H31",
            "available_at": ph.EARLY, "kind": "historical_reply"}
    idx.register(ph.COMPANY, "S", _file_records((HEAD.format(target=target) + body + TAIL).encode(), meta))
    for q in questions:
        client = PD.CachedClient(WORK / "api")
        r = service.ask(question=q, company=ph.COMPANY, division="S", index=idx, client=client, now=NOW, as_of=NOW,
                        scope="history", options=service.Options(expand_query=service.Options().expand_query, relevance_gate=True),
                        settings=load_settings(), cache=cache)
        rows.append({"variant": variant, "target": target, "question": q, "status": r["status"], "answer": r["answer"],
                     "quotes": [qq for c in r["citations"] for qq in c.get("quotes", [])],
                     "dropped": [(d.get("text", "")[:120], d.get("reason", "")) for d in r.get("dropped", [])]})
out.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8")
for x in rows:
    print(f"[{name}] {x['variant']} | {x['question']} | {x['status']}\n  답: {x['answer']}\n  인용: {x['quotes']}\n  버림: {x['dropped']}")
