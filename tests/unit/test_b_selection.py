from optidocu.b_pipeline import selection
from optidocu.b_pipeline.interpret import split_question
from optidocu.b_pipeline.settings import QaSettings
from optidocu.b_pipeline.vectors import VectorCache
from tests.unit.test_b_pipeline import HashEmbedder


def test_mixed_clauses_keep_ambiguous_references_together():
    assert split_question("이번 포장 요구는 무엇인가? H02에서는 어떻게 포장했나?") == (
        "H02에서는 어떻게 포장했나?", "이번 포장 요구는 무엇인가?")
    ambiguous = "현재 RFQ와 H02의 요구가 같은가? 이전 규격은?"
    assert split_question(ambiguous) == (ambiguous, ambiguous)


def test_selector_fallback_is_visible_and_does_not_fetch_a_model(tmp_path, monkeypatch):
    monkeypatch.setenv("OPTIDOCU_QA_RERANKER_DIR", str(tmp_path))
    assert selection.local_selector("rerank12") == ("fusion", None, "local_reranker_missing")
    assert selection.local_selector("fusion") == ("fusion", None, None)


def test_rerank_pool_neighbours_budget_and_source_boundaries():
    def row(doc, line, query_text):
        return {"kind": "current_rfq", "origin": "current_rfq", "doc_id": doc, "evidence_id": f"{doc}-{line}",
                "order": (doc, line), "locator": f"L{line}", "piece": "table_row", "text": query_text}

    current = [row("A", i, f"포장 기준 품목 {i}의 박스 규격입니다.") for i in range(1, 17)]
    current.append(row("다른 문서", 4, "동일 줄이지만 부품 설명 문서입니다."))
    queried = "포장 기준 품목 박스 규격"

    class Reranker:
        def scores(self, query, texts):
            assert query == queried and len(texts) == 12
            assert current[4]["text"] in texts
            return [1000 if text == current[4]["text"] else 500 if text == current[5]["text"] else 0
                    for text in texts]

    rfq, history = selection.choose(passages={"rfq": current, "history": []},
                                    queries={"rfq": (queried, []), "history": (queried, [])}, scope="rfq",
                                    settings=QaSettings(max_sentences=2, budget_chars=240),
                                    vectors=VectorCache(None, HashEmbedder()), reranker=Reranker(),
                                    canonical=True, selector="rerank12", loose=False)
    assert not history
    assert [r["text"] for r in rfq] == [row_["text"] for row_ in current[3:7]]
    assert [r["id"] for r in rfq] == ["R1", "R2", "R3", "R4"]
    assert sum(len(r["text"]) for r in rfq) <= 240
    assert [r["text"] for r in rfq[1]["context"]] == [current[3]["text"], current[5]["text"]]
    assert not any(r["needed"] for r in rfq[1]["context"])


def test_neighbour_over_budget_does_not_displace_selected_core():
    first = "포장 규격 " + "가" * 160 + "."
    second = "포장 조건 " + "나" * 150 + "."
    passages = {"history": [{"kind": "historical_reply", "text": first + " " + second,
                             "doc_id": "품질표", "evidence_id": "표1", "locator": "L1"}], "rfq": []}
    _, history = selection.choose(passages=passages, queries={"history": ("포장 규격", []), "rfq": ("", [])},
                                  scope="history", settings=QaSettings(budget_chars=240),
                                  vectors=VectorCache(None, HashEmbedder()), reranker=None,
                                  canonical=True, selector="fusion", loose=False)
    assert [r["text"] for r in history] == [first]
