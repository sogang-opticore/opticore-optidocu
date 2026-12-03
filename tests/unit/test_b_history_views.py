import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from datetime import datetime, timezone

from optidocu.a_pipeline.history import HistoryIndex
from optidocu.a_pipeline.history_sources import _SnapshotFiles, _file_records, load_frozen_history
from optidocu.b_pipeline.history_views import ViewSelection, is_aggregate_question
from optidocu.b_pipeline.service import Options, ask
from optidocu.ingestion.history_views import project_history
from optidocu.llm import ModelError

INTAKE = """# RFQ 접수·담당배정

문서번호: VIEW-INTAKE · 개정: 1
요청번호: REQ-B-2025-1234
작성·발행: 2025-03-01T09:00:00+09:00

| 구분 | 품번/개정 |
| --- | --- |
| 접수 | B-AX345 / 2 |

| 담당 | 검토 내용 |
| --- | --- |
| A-QA | 소재 변경에 대한 검사 확인 |
"""
ORDER = """# 고객 구매주문

문서번호: ORD-TEST · 개정: 1
요청번호: REQ-B-2025-1234
작성자·역할: B-PUR
작성·발행: 2025-03-04T09:00:00+09:00

| 항목 | 내용 |
| --- | --- |
| 품번·개정 | B-AX345 / 2 |
"""


class Encoder:
    signature = "view-test"

    def encode(self, rows):
        return [[1.0] for _ in rows]


class Client:
    class Config:
        def describe(self):
            return {"model": "fixture"}

    config = Config()

    def __init__(self, error=False):
        self.trace = []
        self.error = error

    def complete(self, stage, instruction, payload, schema):
        assert stage == "B.answer.history_view"
        assert schema is ViewSelection
        if self.error:
            raise ModelError("unavailable")
        self.trace.append({"stage": stage, "status": "ok"})
        return ViewSelection(rows=[r["id"] for r in payload["rows"]])


def records(case, text, name, date, *, include_view=True):
    return _file_records(text.encode(), {
        "source": f"histories/{case}/{name}.md", "kind": "historical_reply", "department": "QA",
        "doc_id": name, "case_id": case, "revision": "1", "available_at": date,
    }, include_view=include_view)


def test_projection_reads_only_registered_history_and_preserves_exact_body_locations():
    doc = project_history(INTAKE.encode(), "histories/H01/intake.md", "H01")
    assert doc["parts"] == {"B-AX345": 9}
    assert doc["topics"]["검사·품질"] == 13
    assert doc["lines"]["9"] == INTAKE.splitlines()[8]
    for source, case in [("histories/E01/intake.md", "E01"), ("histories/D01/intake.md", "H01"),
                         ("company-a/intake.md", "H01"), ("histories/H02/intake.md", "H01")]:
        assert project_history(INTAKE.encode(), source, case) is None
    assert not any(r._view_document for r in records("H01", INTAKE, "intake", "2025-03-01T00:00:00Z",
                                                      include_view=False))
    assert project_history(ORDER.replace("B-PUR", "A-BUY").encode(), "histories/H01/order.md", "H01") is None


def test_registered_view_replacement_and_scope(tmp_path):
    index = HistoryIndex(tmp_path / "index.sqlite", embedder=Encoder())
    earliest = "2025-03-01T00:00:00Z"
    later = "2025-03-04T00:00:00Z"
    intake = records("H01", INTAKE, "intake", earliest)
    order = records("H01", ORDER, "po", later)
    index.register("A", "X", [*intake, *order])
    assert not index.view_documents("other", "X", as_of=later)
    assert not index.view_documents("A", "other", as_of=later)
    assert not index.view_documents("A", "X", as_of=later, department="BUY")
    assert [d["event"] for d in index.view_documents("A", "X", as_of=earliest)] == ["intake"]
    assert {d["event"] for d in index.view_documents("A", "X", as_of=later)} == {"intake", "order"}
    # Replacing a revision with pre-chunked inputs invalidates prior projections atomically.
    index.register("A", "X", [r.model_dump() for r in order])
    assert [d["event"] for d in index.view_documents("A", "X", as_of=later)] == ["intake"]


def test_aggregate_answer_cites_sources_and_distinguishes_request_from_order(tmp_path):
    index = HistoryIndex(tmp_path / "index.sqlite", embedder=Encoder())
    index.register("A", "X", records("H01", INTAKE, "intake", "2025-03-01T00:00:00Z"))
    question = "B-AX345를 주문한 고객이 누구인가?"
    args = dict(question=question, company="A", division="X", index=index, now=datetime.now(timezone.utc),
                options=Options(expand_query=False))
    insufficient = ask(**args, client=Client())
    assert "주문 여부를 판단할 수 없습니다" in insufficient["answer"]
    index.register("A", "X", records("H01", ORDER, "po", "2025-03-04T00:00:00Z"))
    response = ask(**args, client=Client())
    assert response["retrieval"]["history_view"] and response["model"]["calls"] == 1
    assert "고객 B · B-AX345" in response["answer"] and "1건" in response["answer"]
    po = next(c for c in response["citations"] if c["doc_id"] == "po")
    assert "L10" in po["place"] and ORDER.splitlines()[9] in po["quotes"]
    failed = ask(**args, client=Client(error=True))
    assert failed["status"] == "evidence_only" and failed["citations"] and not failed["answer"]
    assert not is_aggregate_question("H03 건 B-AX345에 대해 검사 사항을 모두 정리해")
    assert not is_aggregate_question("그중에 몇 건이야?")


def test_e_packet_with_permitted_h_source_does_not_produce_view():
    # The actual allowlist is mocked; both packets contain the same ordinary H document.
    root = Path(__file__).resolve().parents[2]
    path = "datasets/automotive-rfq/histories/H01/intake.md"
    packet = SimpleNamespace(documents=[{"path": path, "sha256": hashlib.sha256((root / path).read_bytes()).hexdigest()}])
    with patch.object(_SnapshotFiles, "load", return_value=packet) as load:
        from_e = load_frozen_history(root, "E99")
        load.assert_called_once_with("E99", "intake")
        from_d = load_frozen_history(root, "D99")
    assert from_e and from_d
    assert [r.evidence_id for r in from_e] == [r.evidence_id for r in from_d]
    assert not any(r._view_document for r in from_e)
    assert any(r._view_document for r in from_d)


def test_customer_patterns_count_distinct_visible_cases_and_quote_internal_tasks(tmp_path):
    index = HistoryIndex(tmp_path / "index.sqlite", embedder=Encoder())
    early, late = "2025-03-01T00:00:00Z", "2025-03-04T00:00:00Z"
    index.register("A", "X", [*records("H01", INTAKE, "intake", early),
                              *records("H02", INTAKE, "intake", late)])
    response = ask(question="고객 B의 과거 품질 검토 경향은?", company="A", division="X", index=index,
                   now=datetime.fromisoformat(early), options=Options(expand_query=False), client=Client())
    assert "1건 중 1건" in response["answer"] and "접수·담당배정 표" in response["answer"]
    assert "H02" not in response["answer"] and {c["case_id"] for c in response["citations"]} == {"H01"}
    assert any("L13" in c["place"] and INTAKE.splitlines()[12] in c["quotes"] for c in response["citations"])


def test_unsupported_period_does_not_silently_return_all_time_counts():
    assert is_aggregate_question("2025년 5월에 접수된 부품 목록을 알려줘")
    for period in ("2025년", "5월부터 6월", "2025년 5월 2일", "올해 1분기", "2025-05-02 이후"):
        assert not is_aggregate_question(f"{period}에 접수된 부품 목록을 알려줘")


def test_a_customer_letter_before_parts_names_the_customer():
    # 「B 부품을 다룬 사례」는 고객 B 의 사례다 — 품번(B-MP120)의 머리 글자는 고객이 아니다(NUM5 기록 #40)
    from optidocu.b_pipeline.history_views import _CUSTOMER
    found = lambda text: {a or b for a, b in _CUSTOMER.findall(text)}  # noqa: E731
    assert found("B 부품을 다룬 사례 이름 나열해줘") == {"B"} and found("C사 사례 목록") == {"C"}
    assert found("B-MP120 관련 과거 사례를 모두 나열해줘") == set()
