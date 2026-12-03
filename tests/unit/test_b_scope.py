"""B 질의응답의 검색 범위 세 갈래 — 검색 설정 · 검색 조각 묶기 · 검색기 둘 · 출처를 붙인 입력. 모델과 임베딩은 가짜다."""
import json
from datetime import datetime, timezone

import pytest

from optidocu.a_pipeline.history import HistoryIndex
from optidocu.a_pipeline.retrieval import fusion
from optidocu.b_pipeline import answer as A
from optidocu.b_pipeline.chunking import windows
from optidocu.b_pipeline.retrievers import rfq_pool, search_history, search_rfq, upload_sources
from optidocu.b_pipeline.service import ONLY_RFQ, Options, ask, resolve_scope
from optidocu.b_pipeline.settings import QaSettings, RetrieverParams, load_settings, merge
from optidocu.b_pipeline.vectors import VectorCache
from optidocu.ingestion.upload import UploadFile, load_upload
from optidocu.llm import LLMConfig

from tests.unit.test_b_pipeline import HashEmbedder, record

NOW = datetime(2026, 11, 25, 3, 0, tzinfo=timezone.utc)
NAMES = ["가상전자", "모듈사업부", "생산기술팀", "품질팀"]

MAIL = """# 견적 요청

요청번호: REQ-9001 · 대상: VX-MP120 A

VX-MP120 A 의 다음 기간 가격을 요청합니다. 회신 기한은 2026-12-10 17:00 입니다.
고객 목표단가는 지정하지 않습니다. 도착 희망일은 공급확약이 아닙니다.

| 요구번호 | 분야 | 요구 |
| --- | --- | --- |
| R01 | 소재 | SPCC 1.00mm 유지 |
| R02 | 표면 | 무도금 · 방청유 도포 |
| R03 | 포장 | 박스당 40개 · 혼합 금지 |

| 일정번호 | 도착 희망일 | 수량 |
| --- | --- | --- |
| SCH-01 | 2026-12-21 | 1,000개 |
| SCH-02 | 2027-01-11 | 1,000개 |
""".encode()


def rfq_sources():
    return upload_sources([load_upload(UploadFile("doc-1", "request.md", "markdown", MAIL))])


@pytest.fixture
def index(tmp_path):
    idx = HistoryIndex(tmp_path / "h.sqlite3", embedder=HashEmbedder())
    idx.register("가상전자", "모듈사업부", [
        record("PK-03", "표준 포장은 박스당 50개로 한다.", revision="A", start="2025-01-01T00:00:00+09:00"),
        record("H07-ENG", "생산기술팀은 VX-MP120 도금 공정을 외주로 처리하며 사내 도금 설비는 없다고 회신했다.",
               kind="historical_reply", case_id="H07", department="생산기술팀", available="2025-06-01T00:00:00+09:00"),
        record("H07-ASSIGN", "H07 도금 사양 검토는 생산기술팀이 주관하고 품질팀이 협조했다.", kind="assignment",
               case_id="H07", department="생산기술팀", available="2025-06-01T00:00:00+09:00"),
    ])
    return idx


class Scripted:
    """단계마다 받은 입력을 기록하고, 입력을 보고 답을 만드는 가짜 모델."""

    def __init__(self, reply):
        self.config = LLMConfig("local", "http://127.0.0.1:9/v1", "fake")
        self.trace, self.inputs, self.reply, self.schemas = [], [], reply, []

    def complete(self, stage, instruction, payload, schema, *, preamble=""):
        self.inputs.append((stage, instruction, payload))
        self.schemas.append(schema)
        self.trace.append({"stage": stage, "status": "ok"})
        reply = self.reply(payload)
        if stage == "B.answer.both" and "findings" in reply:
            reply = slots(reply)
        return schema.model_validate(reply)


def pick(payload, group, needle):
    return next(s["id"] for s in payload[group]["sentences"] if needle in s["text"])


def slots(reply):
    """한 목록으로 쓴 가짜 답을 both 범위의 칸(current_rfq · comparison · history)으로 — 근거 문장 ID 의 머리 글자로 나눈다."""
    out = {k: v for k, v in reply.items() if k != "findings"} | {"current_rfq": [], "comparison": [], "history": []}
    for finding in reply["findings"]:
        marks = {i[:1] for i in finding["sentence_ids"]}
        out["current_rfq" if marks == {"R"} else "history" if marks == {"H"} else "comparison"].append(finding)
    return out


def scoped(findings, **flags):
    return {"findings": findings, "key_sentence_id": findings[0]["sentence_ids"][0] if findings else None,
            "on_topic": True, "premise_ok": True, "status": "answered" if findings else "insufficient_evidence", **flags}


# ── 검색 설정 ──────────────────────────────────────────────────────────────────────────────────────

def test_settings_defaults_file_env_and_call_overrides(tmp_path):
    base = QaSettings()
    assert (base.history.top_k, base.rfq.top_k, base.both_history_top_k, base.both_rfq_top_k) == (6, 6, 3, 6)
    assert (base.history.rrf_k, base.rfq.rrf_k) == (20, 60) and base.default_scope == "rfq"
    assert base.history.regrouped and base.rfq.regrouped and base.rfq.table_atomic
    assert (base.selector, base.max_sentences, base.mixed_seats, base.budget_chars) == ("rerank12", 10, 18, 1920)
    config = tmp_path / "retrieval.json"
    config.write_text(json.dumps({"_doc": "설명", "history": {"top_k": 7}, "rfq": {"chunk_size": 400, "chunk_overlap": 50},
                                  "both": {"rfq_top_k": 4}}))
    env = {"OPTIDOCU_QA_RETRIEVAL_CONFIG": str(config), "OPTIDOCU_QA_HISTORY_RRF_K": "30",
           "OPTIDOCU_QA_RFQ_TABLE_ATOMIC": "false", "OPTIDOCU_QA_BOTH_HISTORY_TOP_K": "2",
           "OPTIDOCU_QA_DEFAULT_SCOPE": "both", "OPTIDOCU_QA_MAX_SENTENCES": "12"}
    loaded = load_settings(env)
    assert (loaded.history.top_k, loaded.history.rrf_k) == (7, 30)                 # 파일 → 환경 변수
    assert (loaded.rfq.chunk_size, loaded.rfq.chunk_overlap, loaded.rfq.table_atomic) == (400, 50, False)
    assert (loaded.both_history_top_k, loaded.both_rfq_top_k, loaded.default_scope, loaded.max_sentences) == (2, 4, "both", 12)
    once = merge(loaded, {"rfq": {"top_k": 9, "dense_weight": 0.5}})               # 호출마다 덮어쓰기
    assert (once.rfq.top_k, once.rfq.dense_weight, once.rfq.chunk_size) == (9, 0.5, 400)
    assert once.describe()["both"] == {"history_top_k": 2, "rfq_top_k": 4}
    for bad in ({"rfq": {"top_k": 0}}, {"rfq": {"chunk_size": 100, "chunk_overlap": 100}}, {"history": {"nope": 1}},
                {"unknown": 1}, {"rfq": {"table_atomic": "maybe"}}, {"default_scope": "all"},
                {"history": {"dense_weight": 0, "sparse_weight": 0}}):
        with pytest.raises(ValueError):
            merge(QaSettings(), bad)
    with pytest.raises(ValueError):
        load_settings({"OPTIDOCU_QA_RFQ_TOP_K": "many"})
    with pytest.raises(ValueError):
        load_settings({"OPTIDOCU_QA_RETRIEVAL_CONFIG": str(tmp_path / "none.json")})   # 이름을 준 설정 파일이 없으면 알린다
    assert resolve_scope(None, False, base) == "history" and resolve_scope(None, True, base) == "rfq"
    assert resolve_scope("both", True, base) == "both"
    with pytest.raises(ValueError):
        resolve_scope("rfq", False, base)                                           # RFQ 를 고르지 않고는 못 넣는다


def test_committed_config_matches_the_built_in_defaults():
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "configs/b-pipeline/retrieval.json"
    assert merge(QaSettings(), json.loads(path.read_text())) == QaSettings()


# ── 검색 조각 묶기 ─────────────────────────────────────────────────────────────────────────────────

def piece(text, kind="paragraph", section=("s",), header=None):
    return {"text": text, "kind": kind, "section": section, "table_header": header}


def test_windows_pack_by_size_and_overlap_without_cutting_a_piece():
    pieces = [piece("가" * 300), piece("나" * 300), piece("다" * 300), piece("라" * 900), piece("마" * 100)]
    assert windows(pieces, size=0) == [[0], [1], [2], [3], [4]]                      # 0 = 등록 조각 그대로
    assert windows(pieces, size=700) == [[0, 1], [2], [3], [4]]                      # 상한을 넘는 조각은 홀로 · 자르지 않는다
    assert windows(pieces, size=700, overlap=320) == [[0, 1], [1, 2], [3], [4]]      # 앞 조각의 끝 조각으로 시작
    assert windows([piece("가" * 300), piece("나" * 300, section=("t",))], size=700) == [[0], [1]]   # 제목 경로가 바뀌면 새 조각


def test_tables_stay_whole_and_apart_from_prose():
    header = ("항목", "기준")
    rows = [piece(f"항목: {i} · 기준: {'값' * 40}", "table_row", header=header) for i in range(6)]
    pieces = [piece("앞 문단"), *rows, piece("뒤 문단")]
    assert windows(pieces, size=120, table_atomic=True) == [[0], [1, 2, 3, 4, 5, 6], [7]]   # 크기 상한보다 커도 표는 한 조각
    assert windows(pieces, size=120, table_atomic=True, table_max=200) == [[0], [1, 2, 3], [4, 5, 6], [7]]   # 큰 표만 행 경계에서
    assert windows(pieces, size=120, table_atomic=False) == [[0, 1, 2], [3, 4], [5, 6, 7]]   # 끄면 행도 본문처럼 묶인다
    other = [piece("항목: a", "table_row", header=("다른",)), piece("항목: b", "table_row", header=header)]
    assert windows(other, size=0, table_atomic=True) == [[0], [1]]                   # 머리행이 다르면 다른 표
    assert windows(rows[:2], size=0, table_atomic=True) == [[0, 1]]                  # 다시 묶지 않아도 표는 통째로


def test_rfq_pool_keeps_each_table_as_one_search_chunk():
    pool = rfq_pool(rfq_sources(), RetrieverParams(chunk_size=700, chunk_overlap=100))
    tables = [w for w in pool if w["members"][0]["piece"] == "table_row"]
    assert [len(w["members"]) for w in tables] == [3, 2]                              # 요구 표 3행 · 일정 표 2행
    assert all(m["origins"][0]["kind"] == "lines" and m["place"].startswith("L") for w in pool for m in w["members"])
    by_row = rfq_pool(rfq_sources(), RetrieverParams(chunk_size=0, table_atomic=False))
    assert sum(len(w["members"]) for w in by_row) == len(by_row)                      # 다시 묶지 않으면 조각 하나씩


# ── 결합 순위 파라미터 ─────────────────────────────────────────────────────────────────────────────

def test_fusion_defaults_are_unchanged_and_weights_shift_the_order():
    passages = ["도금 외주 처리", "포장 박스 기준", "도금 설비 없음 외주", "검사 성적서 제출"]
    sims = [0.2, 0.9, 0.3, 0.1]
    assert fusion("도금 외주", passages, sims) == fusion("도금 외주", passages, sims, rrf_k=60, weights=(1.0, 1.0, 1.0))
    dense_only = fusion("도금 외주", passages, sims, weights=(1.0, 0.0, 1.0))
    assert dense_only[0] == 1                                                          # 낱말 순위를 끄면 의미 순위 그대로
    lexical_first = fusion("도금 외주", passages, sims, weights=(0.1, 1.0, 1.0))
    assert lexical_first[0] in (0, 2)
    assert fusion("도금 외주", passages, sims, rrf_k=1)[0] in (0, 1, 2)
    with pytest.raises(ValueError):
        fusion("도금", passages, sims, rrf_k=0)


# ── 검색기 둘 ──────────────────────────────────────────────────────────────────────────────────────

def test_two_retrievers_search_separate_pools(index):
    rfq = search_rfq(rfq_sources(), "포장은 박스당 몇 개인가요?", embedder=HashEmbedder(), limit=5,
                     params=RetrieverParams(chunk_size=700), lexical={"~포장", "~박스"})
    assert rfq and all(h["origin"] == "current_rfq" and h["kind"] == "current_rfq" for h in rfq)
    assert any("박스당 40개" in h["text"] for h in rfq) and not any("50개" in h["text"] for h in rfq)
    history = search_history(index, "가상전자", "모듈사업부", "포장은 박스당 몇 개인가요?", as_of=NOW, limit=5,
                             params=RetrieverParams(table_atomic=False), lexical={"~포장", "~박스"})
    assert history and all(h["origin"] == "history" for h in history)
    assert any("50개" in h["text"] for h in history) and not any("40개" in h["text"] for h in history)
    assert all(len(h["members"]) == 1 for h in history)                               # 등록 조각 그대로


def test_history_can_be_regrouped_by_chunk_size(tmp_path):
    idx = HistoryIndex(tmp_path / "h.sqlite3", embedder=HashEmbedder())
    rows = [record("WI-01", f"{n}단계 작업 표준 설명이다.", locator=f"L{n}", title="WI-01 / 절차") for n in range(1, 7)]
    idx.register("가상전자", "모듈사업부", rows)
    one = search_history(idx, "가상전자", "모듈사업부", "작업 표준", as_of=NOW, limit=10,
                         params=RetrieverParams(chunk_size=60, chunk_overlap=0, per_document=0))
    assert [len(h["members"]) for h in sorted(one, key=lambda h: h["members"][0]["locator"])] == [3, 3]
    assert {m["evidence_id"] for h in one for m in h["members"]} == {r["evidence_id"] for r in idx.records(
        "가상전자", "모듈사업부", as_of=NOW)}                                            # 등록 조각은 그대로 남는다


@pytest.fixture
def cases(tmp_path):
    """사례 번호가 조각 글에는 없는 과거 사례 둘 — 실제 자료처럼 번호는 문서 머리에만 있다."""
    idx = HistoryIndex(tmp_path / "cases.sqlite3", embedder=HashEmbedder())
    reply = dict(kind="historical_reply", available="2025-06-01T00:00:00+09:00")
    head7 = {"codes": ["req-v-2025-0007", "vx-mp120"]}                                 # 문서 머리말의 번호
    idx.register("가상전자", "모듈사업부", [
        {**record("H07-CAP", "운송은 20상자 1회로 잡았다.", case_id="H07", department="생산관리팀", **reply), **head7},
        {**record("H07-QA", "버 검사는 전수로 하고 성적서를 붙였다.", case_id="H07", department="품질팀", **reply), **head7},
        {**record("H07-INTAKE", "요청번호 REQ-V-2025-0007 을 접수했다.", kind="assignment", case_id="H07",
                  department="영업팀", available="2025-06-01T00:00:00+09:00"), **head7},
        {**record("H09-CAP", "운송은 12상자 2회로 잡았고 운송비는 따로 청구했다.", case_id="H09", department="생산관리팀",
                  **reply), "codes": ["h09-cap", "req-v-2025-0009", "vx-mp120"]},
        record("H09-QA", "VX-MP120 버 검사는 샘플 5개로 했다. 앞선 REQ-V-2025-0007 건을 참고했다.", case_id="H09",
               department="품질팀", **reply),
        {**record("H07-ENG", "VX-MP120 금형은 기존 것을 쓴다.", case_id="H07", department="생산기술팀", **reply), **head7},
        record("PK-03", "운송 상자는 표준 상자를 쓴다. QS-12 검사 기준을 따른다.", revision="A",
               start="2025-01-01T00:00:00+09:00"),
        record("QS-12", "QS-12 검사 기준 — 버 검사는 로트마다 한다.", revision="B", start="2025-01-01T00:00:00+09:00"),
        record("H09-ENG", "QS-12 에 따라 검사했다.", case_id="H09", department="생산기술팀", **reply),
    ])
    return idx


def test_a_question_that_names_a_past_case_is_searched_inside_that_case(cases):
    find = lambda q, **k: cases.named_cases("가상전자", "모듈사업부", q, as_of=NOW, **k)      # noqa: E731
    assert find("H07 에서 잡은 운송 회차와 상자 수는?") == ["H07"]
    assert find("h09 건의 버 검사는 어떻게 했나요?") == ["H09"]
    assert find("H070 운송") == [] and find("운송 회차와 상자 수는?") == []
    # 번호가 나오는 기록의 대부분(80% 이상)이 한 사례의 것이면 그 사례를 가리킨다 — 다른 사례가 한 번 언급해도 그렇다
    assert find("REQ-V-2025-0007 건의 운송은 어떻게 잡았어?") == ["H07"]
    # 조각 글에는 없고 문서 머리말에만 적힌 요청번호도 그 사례를 가리킨다
    assert find("REQ-V-2025-0009 건에서는 운송비를 어떻게 했어?") == ["H09"]
    # 여러 사례에 걸친 번호(품번) · 사내 문서의 번호(기준 번호)는 사례를 가리키지 않는다
    assert find("VX-MP120 버 검사는?") == [] and find("QS-12 검사 기준은?") == []
    assert cases.named_cases("가상전자", "모듈사업부", "H07 운송", as_of="2025-01-01T00:00:00+09:00") == []

    params = RetrieverParams(table_atomic=False, per_document=0)
    question = "H07 에서 잡은 운송 회차와 상자 수는?"
    focused = search_history(cases, "가상전자", "모듈사업부", question, as_of=NOW, params=params, limit=3)
    assert [h["case_id"] for h in focused] == ["H07"] * 3 and all(h["case_focus"] == "H07" for h in focused)
    assert focused[0]["doc_id"] == "H07-CAP"
    # 그 사례의 기록이 모자라면 남는 자리만 전체 순위로 채운다(겹치지 않게)
    filled = search_history(cases, "가상전자", "모듈사업부", question, as_of=NOW, params=params, limit=6)
    assert [h["case_id"] for h in filled[:4]] == ["H07"] * 4 and len(filled) == 6
    assert len({h["evidence_id"] for h in filled}) == 6 and not any(h.get("case_focus") for h in filled[4:])
    # 다시 묶는 검색 조각에서도 같다
    regrouped = search_history(cases, "가상전자", "모듈사업부", question, as_of=NOW, limit=2,
                               params=RetrieverParams(chunk_size=300, per_document=0))
    assert {m["case_id"] for h in regrouped for m in h["members"]} == {"H07"}
    # 끄면 지금까지처럼 전체에서 찾는다
    plain = search_history(cases, "가상전자", "모듈사업부", question, as_of=NOW, limit=3,
                           params=RetrieverParams(table_atomic=False, per_document=0, case_focus=False))
    assert not any(h.get("case_focus") for h in plain) and {h["case_id"] for h in plain} != {"H07"}


def test_records_of_a_named_case_are_kept_without_a_shared_word(cases):
    # 사례의 기록은 질문과 다른 말로 적혀 있을 수 있다(「첫 납품」 ↔ 「운송은 20상자 1회」) — 질문이 지목한 사례에서 찾은
    # 조각은 관련성 필터와 답의 관계 점검에서 빼지 않는다(NUM5 기록 #33). 지목하지 않은 조각은 그대로 거른다.
    def reply(payload):
        found = [s["id"] for s in payload["sentences"] if "20상자" in s["text"]]
        return {"findings": [{"sentence_ids": found, "text": "운송은 20상자 1회로 잡았습니다."}] if found else [],
                "premise_ok": True, "status": "answered" if found else "insufficient_evidence"}
    client = Scripted(reply)
    result = ask(question="H07 에서 첫 납품은 어떻게 했어?", company="가상전자", division="모듈사업부", index=cases,
                 client=client, now=NOW, names=NAMES, scope="history")
    assert result["status"] == "answered" and [c["doc_id"] for c in result["citations"]] == ["H07-CAP"]
    assert {r["case_focus"] for r in result["retrieved"] if r.get("case_focus")} == {"H07"}
    plain = Scripted(reply)
    result = ask(question="첫 납품은 어떻게 했어?", company="가상전자", division="모듈사업부", index=cases, client=plain,
                 now=NOW, names=NAMES, scope="history")
    assert result["status"] == "insufficient_evidence" and plain.inputs == []          # 사례를 부르지 않으면 예전처럼


def test_focused_citation_candidate_preserves_a_second_fact_in_the_named_case(cases):
    def reply(payload):
        rows = payload["sentences"]
        findings = [{"sentence_ids": [s["id"]], "text": s["text"]} for s in rows
                    if "전수로" in s["text"] or "20상자" in s["text"]]
        return {"findings": findings, "premise_ok": True, "status": "answered"}

    def answer(preserve):
        return ask(question="H07 버 검사는 전수로 했나? 납품은?", company="가상전자", division="모듈사업부",
                   index=cases, client=Scripted(reply), now=NOW, scope="history", settings=QaSettings(selector="fusion"),
                   options=Options(preserve_focused_citations=preserve, trim_per_finding=False))["answer"]

    assert "20상자" not in answer(False)
    assert "20상자" in answer(True)


def test_sources_of_a_past_case_carry_its_request_number(cases):
    # 사례를 대표하는 번호 — 그 사례 문서들의 머리말에 가장 많이 나오고 거의 그 사례에만 나오는 번호(요청번호).
    # 여러 사례에 걸친 품번(VX-MP120)과 문서 자신의 번호(H09-CAP)는 고르지 않는다(NUM5 기록 #36).
    assert cases.case_requests("가상전자", "모듈사업부", as_of=NOW) == {"H07": "REQ-V-2025-0007", "H09": "REQ-V-2025-0009"}
    client = Scripted(lambda p: {"findings": [{"sentence_ids": [s["id"] for s in p["sentences"] if "20상자" in s["text"]],
                                               "text": "REQ-V-2025-0007 건의 운송은 20상자 1회로 잡았습니다."}],
                                 "premise_ok": True, "status": "answered"})
    result = ask(question="REQ-V-2025-0007 건의 운송은 어떻게 잡았어?", company="가상전자", division="모듈사업부",
                 index=cases, client=client, now=NOW, names=NAMES, scope="history")
    sources = {s["source"] for s in client.inputs[-1][2]["sentences"] if "사례 H07" in s["source"]}
    assert sources and all("사례 H07(요청번호 REQ-V-2025-0007)" in s for s in sources)
    assert result["status"] == "answered"                     # 답이 부른 요청번호는 인용한 사례의 번호라 버리지 않는다


def test_a_past_case_described_without_its_number_is_picked_by_its_metadata(tmp_path):
    # 번호 없이 묘사한 사례(「3월에 접수한 B-MP120 A 1,502개 건」) — 같은 품번을 다룬 사례끼리는 판 · 달 · 수량으로 가르고,
    # 애매하면 고르지 않는다. 혼합 질문은 「… 건」 구절의 단서만 쓴다(「이번 C-CP120」은 현재 RFQ 의 품번이다)(NUM5 기록 #39).
    from optidocu.b_pipeline import case_routing as R

    idx = HistoryIndex(tmp_path / "route.sqlite3", embedder=HashEmbedder())
    reply = dict(kind="historical_reply")
    idx.register("가상전자", "모듈사업부", [
        {**record("H05-ENG", "B-MP120 A 반복품 1,502개 검토. 마지막 부분상자는 수량을 표시했다.", case_id="H05",
                  available="2025-03-05T15:30:00+09:00", **reply), "target": "PRG-B-E1 / B-MP120 A"},
        {**record("H12-BUY", "B-MP120 A 원천 변경 검토. 1,360개 기준으로 조달했다.", case_id="H12",
                  available="2025-05-28T16:10:00+09:00", **reply), "target": "PRG-B-E1 / B-MP120 A"},
        {**record("H07-QA", "C-HB110 B 임시 조립검증 300개 — 수치형 버 검사는 미확립이다.", case_id="H07",
                  available="2025-04-03T10:00:00+09:00", **reply), "target": "PRG-C-H1 / C-HB110 B"},
        {**record("H18-CAP", "C-CP120 포장 · 보관 일정 검토.", case_id="H18", available="2025-07-01T09:00:00+09:00", **reply),
         "target": "C-CP120"},
    ])
    docs = idx.case_documents("가상전자", "모듈사업부", as_of=NOW)
    assert set(docs) == {"H05", "H07", "H12", "H18"} and docs["H05"][0]["month"] == 3
    assert R.route("3월에 접수한 B-MP120 A 1,502개 건에서 마지막 포장은 어떻게 표시했어?", docs) == "H05"
    assert R.route("5월 B-MP120 A 원천 변경 건의 조달 기준은?", docs) == "H12"
    assert R.route("B-MP120 A 건의 포장은?", docs) is None                         # 같은 품번 · 판 둘 — 애매하면 고르지 않는다
    assert R.route("이번 C-CP120 의 납품 조건은? C-HB110 B판 임시 조립검증 건과 견줘줘.", docs, mixed=True) == "H07"
    assert R.route("이번 C-CP120 의 납품 조건은?", docs, mixed=True) is None          # 현재 RFQ 의 품번으로 고르지 않는다
    assert R.cues("포장 조건을 정리해줘", mixed=False)["terms"] == set()            # 「조건」의 건은 사례 이름이 아니다
    hits = search_history(idx, "가상전자", "모듈사업부", "3월에 접수한 B-MP120 A 1,502개 건의 포장 표시는?", as_of=NOW,
                          params=RetrieverParams(table_atomic=False, per_document=0), limit=2)
    assert hits[0]["case_focus"] == "H05" and hits[0]["case_routed"]
    plain = search_history(idx, "가상전자", "모듈사업부", "3월에 접수한 B-MP120 A 1,502개 건의 포장 표시는?", as_of=NOW,
                           params=RetrieverParams(table_atomic=False, per_document=0, case_route=False), limit=2)
    assert not any(h.get("case_focus") for h in plain)                              # 끄면 지금까지처럼
    # 사례 단서가 없으면 본문 대조(2단계) — 그 사례에만 있는 날짜 · 기호 · 낱말이 2배 이상 앞설 때만
    idx.register("가상전자", "모듈사업부", [
        {**record("H07-CAP", "4월22일 반송분 최종QA13:10–14:02, PK15:40. E3/E4 재마감은 DB에 반영했다.", case_id="H07",
                  available="2025-04-03T10:00:00+09:00", **reply), "target": "PRG-C-H1 / C-HB110 B"}])
    docs = idx.case_documents("가상전자", "모듈사업부", as_of=NOW)
    assert R.route("4월 22일 반송분의 최종 QA와 포장은 같은 시간대였어?", docs) == "H07"
    assert R.route("4월 22일 반송분의 최종 QA와 포장은 같은 시간대였어?", docs, content=False) is None
    assert R.route("포장은 어떻게 했어?", docs) is None                                   # 흔한 낱말만으로는 고르지 않는다
    meta = R.metadata(docs, {"H07": "REQ-C-2025-0007"})["H07"]
    assert meta["customer"] == "C" and ("C-HB110", "B") in meta["part_places"] and "PRG-C-H1" in meta["programs"]
    assert "과거 사례 H07" in R.render(meta) and "C-HB110 B: 문서 2건" in R.render(meta)


def test_case_list_questions_are_answered_from_case_metadata(tmp_path):
    # 「B 부품을 다룬 사례 이름 나열해줘」 — 사례 메타데이터(대표 품번 · 고객 · 접수일)로 모두 답한다. 모델을 부르지 않는다.
    # 한 사례의 내용을 묻는 질문 · 사례를 번호로 부른 질문은 보통 질의응답으로 간다(NUM5 기록 #40).
    from optidocu.b_pipeline import case_list as L

    assert L.is_case_list("B 부품을 다룬 사례 이름 나열해줘") and L.is_case_list("3월에 접수한 과거 사례는 어떤 것들이 있어?")
    assert not L.is_case_list("H07 에서 운송은 어떻게 했어?") and not L.is_case_list("3월 C-HB110 B 건에서 포장비는 얼마였어?")
    assert L.conditions("B 부품을 다룬 사례 이름 나열해줘")["customers"] == {"B"}
    assert L.conditions("C-HB110 B판 사례는 몇 건이야?")["parts"] == {("C-HB110", "B")}

    idx = HistoryIndex(tmp_path / "list.sqlite3", embedder=HashEmbedder())
    reply = dict(kind="historical_reply")
    idx.register("가상전자", "모듈사업부", [
        {**record("H05-INTAKE", "B-MP120 A 1,502개 RFQ 를 접수하고 담당을 배정했다.", case_id="H05", title="RFQ 접수·담당배정",
                  available="2025-03-04T10:00:00+09:00", **reply), "target": "L01 / B-MP120 A", "issued": "2025-03-04",
         "codes": ["req-b-2025-0005"]},
        {**record("H12-BUY", "B-MP120 A 원천 변경 검토.", case_id="H12", available="2025-05-28T16:10:00+09:00", **reply),
         "target": "PRG-B-E1 / B-MP120 A", "codes": ["req-b-2025-0012"]},
        {**record("H07-QA", "C-HB110 B 수치형 버 검사는 미확립이다. 앞선 B-MP120 견적은 쓰지 않는다.", case_id="H07",
                  available="2025-04-03T10:00:00+09:00", **reply), "target": "PRG-C-H1 / C-HB110 B", "codes": ["req-c-2025-0007"]},
    ])
    client = Scripted(lambda p: pytest.fail("사례 목록은 모델을 부르지 않는다"))
    result = ask(question="B 부품을 다룬 사례 이름 나열해줘", company="가상전자", division="모듈사업부", index=idx,
                 client=client, now=NOW, names=NAMES, scope="history")
    assert result["status"] == "answered" and result["retrieval"]["case_list"] and client.inputs == []
    assert "2건" in result["answer"] and "사례 H05(요청번호 REQ-B-2025-0005)" in result["answer"] and "H12" in result["answer"]
    assert {c["case_id"] for c in result["citations"]} == {"H05", "H12"} and "H07" not in result["answer"]
    listed = ask(question="B-MP120 관련 과거 사례를 모두 나열해줘", company="가상전자", division="모듈사업부", index=idx,
                 client=client, now=NOW, names=NAMES, scope="history")
    assert {c["case_id"] for c in listed["citations"]} == {"H05", "H12"}      # H07 은 B-MP120 을 지나가며 말했을 뿐
    march = ask(question="3월에 접수한 과거 사례는 어떤 것들이 있어?", company="가상전자", division="모듈사업부", index=idx,
                client=client, now=NOW, names=NAMES, scope="history")
    assert {c["case_id"] for c in march["citations"]} == {"H05"} and "접수 2025-03-04" in march["answer"]
    none = ask(question="C-CP120 관련 과거 사례를 모두 나열해줘", company="가상전자", division="모듈사업부", index=idx,
               client=client, now=NOW, names=NAMES, scope="history")
    assert none["status"] == "insufficient_evidence" and not none["citations"]


def test_an_ambiguous_past_case_is_asked_back_with_candidates(tmp_path):
    # 번호 없이 묘사한 사례가 둘과 맞아 갈리지 않으면 답 대신 후보를 보여 주고 되묻는다. 후보의 다시 묻기 문장(사례 번호를
    # 넣음)으로 물으면 그 사례에서 찾아 답한다. 달처럼 갈리는 단서가 있으면 되묻지 않는다(NUM5 기록 #41).
    idx = HistoryIndex(tmp_path / "ask.sqlite3", embedder=HashEmbedder())
    reply = dict(kind="historical_reply")
    idx.register("가상전자", "모듈사업부", [
        {**record("H05-ENG", "B-MP120 A 마지막 부분상자는 수량을 표시했다.", case_id="H05",
                  available="2025-03-05T15:30:00+09:00", **reply), "target": "PRG-B-E1 / B-MP120 A", "issued": "2025-03-05"},
        {**record("H12-PK", "B-MP120 A 부분상자는 라벨에 잔량을 적었다.", case_id="H12",
                  available="2025-05-28T16:10:00+09:00", **reply), "target": "PRG-B-E1 / B-MP120 A", "issued": "2025-05-28"},
    ])

    def reply_with(payload):
        found = [s["id"] for s in payload["sentences"] if "부분상자" in s["text"]][:1]
        return {"findings": [{"sentence_ids": found, "text": "부분상자는 수량을 표시했습니다."}] if found else [],
                "premise_ok": True, "status": "answered" if found else "insufficient_evidence"}
    client = Scripted(reply_with)
    asked = ask(question="B-MP120 A 건에서 마지막 부분상자는 어떻게 표시했어?", company="가상전자", division="모듈사업부",
                index=idx, client=client, now=NOW, names=NAMES, scope="history")
    assert asked["status"] == "needs_clarification" and client.inputs == []
    assert [c["case_id"] for c in asked["candidates"]] == ["H05", "H12"] and "H05" in asked["answer"]
    chosen = ask(question=asked["candidates"][0]["question"], company="가상전자", division="모듈사업부", index=idx,
                 client=client, now=NOW, names=NAMES, scope="history")
    assert chosen["status"] == "answered" and {c["case_id"] for c in chosen["citations"]} == {"H05"}
    dated = ask(question="3월 B-MP120 A 건에서 마지막 부분상자는 어떻게 표시했어?", company="가상전자", division="모듈사업부",
                index=idx, client=client, now=NOW, names=NAMES, scope="history")
    assert dated["status"] == "answered"                                     # 달이 갈라 주면 되묻지 않는다
    from optidocu.b_pipeline import case_routing as R
    docs = idx.case_documents("가상전자", "모듈사업부", as_of=NOW)
    assert R.ambiguous("이번 B-MP120 A 건은 몇 상자야?", docs, mixed=True) == []      # 「이번 … 건」은 현재 RFQ
    assert R.ambiguous("3월에 접수한 C-HB110 B 개정 건의 포장은?", docs) == []        # 댄 품번을 다룬 사례가 없으면 후보도 없다
    plain = ask(question="B-MP120 A 건에서 마지막 부분상자는 어떻게 표시했어?", company="가상전자", division="모듈사업부",
                index=idx, client=client, now=NOW, names=NAMES, scope="history", options=Options(clarify=False))
    assert plain["status"] != "needs_clarification"                           # 끄면 지금까지처럼 답한다


def test_a_revision_match_does_not_decide_when_another_case_has_no_revision(tmp_path):
    # 「4월에 접수한 B-EM110 B 개정 건」 — 판(B)이 맞은 사례가 2점 앞서도, 같은 품번의 다른 사례가 보이는 문서에 판이 없으면
    # 그 사례가 정답일 수 있다. 확정하지 않고 같은 품번의 사례를 후보로 되묻는다(NUM5 기록 #41).
    from optidocu.b_pipeline import case_routing as R
    idx = HistoryIndex(tmp_path / "rev.sqlite3", embedder=HashEmbedder())
    reply = dict(kind="historical_reply")
    idx.register("가상전자", "모듈사업부", [
        {**record("H23-CAP", "B-EM110 B 재배정 조건을 검토했다.", case_id="H23", available="2025-09-15T10:00:00+09:00", **reply),
         "target": "PRG-B-E1 / B-EM110 B", "issued": "2025-09-15"},
        {**record("H10-ALLOC", "개조 · 시험 · 양산 조건부 배정표.", case_id="H10", available="2025-05-07T10:00:00+09:00", **reply),
         "codes": ["b-em110", "req-b-2025-0010"], "issued": "2025-05-07"},
    ])
    docs = idx.case_documents("가상전자", "모듈사업부", as_of=NOW)
    question = "B-EM110 B 개정 건에서 PR 셋업은 언제 했어?"
    assert R.route(question, docs) is None and R.ambiguous(question, docs) == ["H23", "H10"]
    assert R.route("B-EM110 B 개정 건에서 재배정 조건은?", {"H23": docs["H23"]}) == "H23"   # 판을 모르는 사례가 없으면 고른다


def test_a_case_described_with_a_part_no_case_handled_is_not_answered_from_another_part(tmp_path):
    # 품번을 대며 묘사한 사례 — 1단계에서 그 품번을 다룬 사례가 없으면 2단계(본문 대조)가 날짜 · 낱말만으로 다른 품번의
    # 사례를 골랐다. 질문이 댄 품번을 다루지 않은 사례는 고르지도 되묻지도 않고, 그 기록을 근거로 쓰지도 않는다(PR #31 리뷰).
    from optidocu.b_pipeline import case_routing as R
    idx = HistoryIndex(tmp_path / "part.sqlite3", embedder=HashEmbedder())
    reply = dict(kind="historical_reply")
    idx.register("가상전자", "모듈사업부", [
        {**record("H01-RET", "B-MP120 4월 22일 반송분은 재검사 후 4월 24일 다시 보냈다.", case_id="H01",
                  available="2025-04-22T10:00:00+09:00", **reply), "target": "PRG-B-E1 / B-MP120", "issued": "2025-04-22"},
        {**record("H02-REP", "C-HB110 5월 10일 회신에서 포장 수량을 정했다.", case_id="H02",
                  available="2025-05-10T10:00:00+09:00", **reply), "target": "PRG-C-H1 / C-HB110", "issued": "2025-05-10"},
    ])
    docs = idx.case_documents("가상전자", "모듈사업부", as_of=NOW)
    assert R.route("4월 22일 B-MP120 건의 반송은?", docs) == "H01"
    assert R.route("4월 22일 B-EM110 건의 반송은?", docs) is None and R.ambiguous("4월 22일 B-EM110 건의 반송은?", docs) == []
    assert R.route("4월 22일 반송분은 어떻게 했어?", docs) == "H01"              # 품번을 대지 않으면 본문 대조로 고른다

    def reply_with(payload):
        found = [s["id"] for s in payload["sentences"] if "반송" in s["text"]][:1]
        return {"findings": [{"sentence_ids": found, "text": "반송분은 재검사 후 4월 24일 다시 보냈습니다."}] if found else [],
                "premise_ok": True, "status": "answered" if found else "insufficient_evidence"}
    client = Scripted(reply_with)
    other = ask(question="4월 22일 B-EM110 건의 반송은 어떻게 처리했어?", company="가상전자", division="모듈사업부",
                index=idx, client=client, now=NOW, names=NAMES, scope="history")
    assert other["status"] == "insufficient_evidence" and not other["citations"]
    assert not any(s["passage"].get("case_id") == "H01" for s in other.get("sentences", []))
    assert not any("H01" in s["source"] for _, _, payload in client.inputs for s in payload.get("sentences", []))
    right = ask(question="4월 22일 B-MP120 건의 반송은 어떻게 처리했어?", company="가상전자", division="모듈사업부",
                index=idx, client=client, now=NOW, names=NAMES, scope="history")
    assert right["status"] == "answered" and {c["case_id"] for c in right["citations"]} == {"H01"}
    assert "4월 24일" in right["answer"]


def test_an_intake_month_list_counts_only_cases_whose_intake_date_is_known(tmp_path):
    # 「3월에 접수한 사례」 — 접수일이 확인된 사례만 목록 · 첫 줄의 건수에 넣는다. 2월에 접수하고 3월에 회신한 H03 은 접수 문서가
    # 보이면 2월 건이고, 3월 회신만 보이면 3월 건수에서 빠져 「접수일 미확인 후보」로만 나온다. 「3월에 처리한」은 3월 회신으로
    # 넣는다(PR #30 리뷰).
    reply = dict(kind="historical_reply")
    intake_h05 = {**record("H05-INTAKE", "B-MP120 A RFQ 를 접수하고 담당을 배정했다.", case_id="H05", title="RFQ 접수·담당배정",
                           available="2025-03-04T10:00:00+09:00", **reply), "target": "B-MP120 A", "issued": "2025-03-04"}
    intake_h03 = {**record("H03-INTAKE", "C-HB110 B RFQ 를 접수하고 담당을 배정했다.", case_id="H03", title="RFQ 접수·담당배정",
                           available="2025-02-20T10:00:00+09:00", **reply), "target": "C-HB110 B", "issued": "2025-02-20"}
    reply_h03 = {**record("H03-REPLY", "C-HB110 B 포장 조건을 회신했다.", case_id="H03", available="2025-03-12T10:00:00+09:00",
                          **reply), "target": "C-HB110 B", "issued": "2025-03-12"}
    client = Scripted(lambda p: pytest.fail("사례 목록은 모델을 부르지 않는다"))

    def listing(rows, question):
        idx = HistoryIndex(tmp_path / f"intake-{len(rows)}.sqlite3", embedder=HashEmbedder())
        idx.register("가상전자", "모듈사업부", rows)
        return ask(question=question, company="가상전자", division="모듈사업부", index=idx, client=client, now=NOW,
                   names=NAMES, scope="history")

    seen = [intake_h05, intake_h03, reply_h03]                          # 접수 문서가 보인다
    feb = listing(seen, "2월에 접수한 과거 사례는 어떤 것들이 있어?")
    assert feb["answer"].startswith("조건에 맞는 과거 사례는 1건입니다") and "사례 H03" in feb["answer"]
    march = listing(seen, "3월에 접수한 과거 사례는 어떤 것들이 있어?")
    assert {c["case_id"] for c in march["citations"]} == {"H05"} and "H03" not in march["answer"]

    unseen = [intake_h05, reply_h03]                                    # 3월 회신만 보인다
    march = listing(unseen, "3월에 접수한 과거 사례는 어떤 것들이 있어?")
    first, *rest = march["answer"].splitlines()
    assert first == "조건에 맞는 과거 사례는 1건입니다(접수일이 확인된 사례)." and rest[0].startswith("사례 H05")
    assert rest[1].startswith("접수일 미확인 후보 1건") and rest[2].startswith("사례 H03") and "접수 문서 없음" in rest[2]
    assert march["retrieval"]["unconfirmed_cases"] == ["H03"] and {c["case_id"] for c in march["citations"]} == {"H05", "H03"}
    handled = listing(unseen, "3월에 처리한 과거 사례는 어떤 것들이 있어?")
    assert handled["answer"].startswith("조건에 맞는 과거 사례는 2건입니다.") and not handled["retrieval"]["unconfirmed_cases"]
    only = listing([reply_h03], "3월에 접수한 과거 사례는 어떤 것들이 있어?")
    assert only["answer"].startswith("조건에 맞는 과거 사례는 0건입니다(접수일이 확인된 사례).") and "사례 H03" in only["answer"]


def test_a_value_from_a_document_on_several_parts_keeps_the_record_and_leaves_its_part_unconfirmed(tmp_path):
    # PR #29 리뷰(지우)의 다섯 경우. 모의 모델은 질문의 품번을 답에 직접 쓴다 — 대조가 그 품번을 받아 주는지 · 버리는지 본다.
    # 대상 품번이 하나면 그 품번의 값으로 답하고, 여럿인데 본문이 품번을 나누지 않았으면 기록된 원문을 보이고 어느 품번에
    # 적용되는지는 단정하지 않는다(품번으로 단정한 모델 문장 뒤에 안내만 붙이지 않는다).
    import itertools
    import re
    serial = itertools.count()
    question = "H31 건에서 {}는 상자당 몇 개로 포장했어?"
    reply = dict(kind="historical_reply", case_id="H31", available="2025-06-10T10:00:00+09:00")

    def model(payload):
        part = next(iter(re.findall(r"[A-Z]{1,2}-[A-Z]{2}\d{3} [A-Z]\d?", payload["question"])), "")
        rows = [s for s in payload["sentences"] if "개" in s["text"]]
        pick = next((s for s in rows if part and part.split()[0] in s["text"]), rows[0])
        count = re.search(r"(\d+)개", pick["text"]).group(1)
        return {"findings": [{"sentence_ids": [pick["id"]], "text": f"{part}는 상자당 {count}개로 포장했습니다." if part
                              else f"상자당 {count}개로 포장했습니다."}], "premise_ok": True, "status": "answered"}

    def fixed(text):
        return lambda payload: {"findings": [{"sentence_ids": [payload["sentences"][0]["id"]], "text": text}],
                                "premise_ok": True, "status": "answered"}

    def ask_about(target, bodies, asked, answer_with=model):
        idx = HistoryIndex(tmp_path / f"parts-{next(serial)}.sqlite3", embedder=HashEmbedder())
        idx.register("가상전자", "모듈사업부", [{**record("H31-PK", body, locator=f"L{10 + n}", **reply), "target": target}
                                          for n, body in enumerate(bodies)])
        return ask(question=asked, company="가상전자", division="모듈사업부", index=idx, client=Scripted(answer_with), now=NOW,
                   names=NAMES, scope="history")

    plain = "상자당 50개로 BX-40 상자에 포장한다."
    # 1. 대상 품번 하나 — 그 품번의 값으로 답한다. 본문에 없는 수량 · 다른 품번을 넣은 답은 버린다
    one = ask_about("PRG-C-H1 / C-HB110 B", [plain], question.format("C-HB110 B"))
    assert one["answer"] == "C-HB110 B는 상자당 50개로 포장했습니다. [1]" and one["citations"][0]["quotes"] == [plain]
    for wrong in ("C-HB110 B는 상자당 60개로 포장했습니다.", "C-CP120 P0는 상자당 50개로 포장했습니다."):
        refused = ask_about("PRG-C-H1 / C-HB110 B", [plain], question.format("C-HB110 B"), fixed(wrong))
        assert refused["status"] == "insufficient_evidence" and not refused["citations"], wrong
    two = "L01 / C-HB110 B · L02 / C-CP120 P0 / PRG-C-H1"
    # 2. 품번별 표 — 묻는 품번의 행, 안내 없음
    table = ["요청행: L01 · 품번: C-HB110 B · 상자당 수량: 50개", "요청행: L02 · 품번: C-CP120 P0 · 상자당 수량: 30개"]
    for part, count, row in (("C-HB110 B", 50, table[0]), ("C-CP120 P0", 30, table[1])):
        answered = ask_about(two, table, question.format(part))
        assert answered["answer"] == f"{part}는 상자당 {count}개로 포장했습니다. [1]" and answered["citations"][0]["quotes"] == [row]
    # 3. 두 품번 모두를 말한 공통 문장 — 어느 품번이든 50개, 안내 없음
    common = "L01 C-HB110 B · L02 C-CP120 P0 모두 상자당 50개로 BX-40 상자에 포장한다."
    for part in ("C-HB110 B", "C-CP120 P0"):
        assert ask_about(two, [common], question.format(part))["answer"] == f"{part}는 상자당 50개로 포장했습니다. [1]"
    # 4. 머리말에만 두 품번 — 꼴이 다른 품번 조합(AB-CP120)도. 모델이 품번으로 단정해도 기록된 원문과 대상 품번만 보인다
    for target, parts in ((two, "C-HB110 B · C-CP120 P0"), ("L01 / C-HB110 B · L02 / AB-CP120 P0 / PRG-C-H1", "C-HB110 B · AB-CP120 P0")):
        for part in parts.split(" · "):
            marked = ask_about(target, [plain], question.format(part))
            assert marked["status"] == "answered" and marked["citations"][0]["quotes"] == [plain]
            assert marked["answer"] == (f"문서에는 「{plain}」라고 기록돼 있습니다. 대상 품번은 {parts}이며, 인용한 본문만으로는 "
                                        "어느 품번에 적용되는지 확인되지 않습니다. [1]")
            assert marked["findings"][0]["unattributed"] == parts.split(" · ")
    # 5. 품번을 대지 않은 질문 — 안내를 붙이지 않는다
    general = ask_about(two, [plain], "H31 건의 상자당 포장 수량은?")
    assert general["answer"] == "상자당 50개로 포장했습니다. [1]" and "unattributed" not in general["findings"][0]

    def unattributed(text, target=two, asked="C-HB110 의 상자당 수량은?"):
        return A.unattributed(asked, [{"text": text, "target": target}])
    assert unattributed("L01 은 상자당 50개.") == [] and unattributed("L02 는 상자당 30개.") == []   # 줄 번호가 품번을 가리킴
    assert unattributed("상자당 50개.", "B-EM110/B · B-MP120/A", "B-EM110 의 포장은?") == ["B-EM110/B", "B-MP120/A"]
    assert unattributed("상자당 50개.", "L01 · PRG-C-H1 · C-HB110 · DWG-C-HB110/B · LOT-H07-C110-B") == []   # 품번 하나


def test_rfq_document_headers_do_not_crowd_out_the_body():
    first = """# 견적 요청서

문서번호: REQ-9001-RFQ · 개정: 1.0
요청번호: REQ-9001 · 대상: VX-MP120 A

VX-MP120 A 견적을 요청합니다. 포장은 박스당 40개입니다.
""".encode()
    second = """# 견적 요청 일정

문서번호: REQ-9001-SCH · 개정: 1.0
요청번호: REQ-9001 · 대상: VX-MP120 A

회신 기한은 2026-12-10 17:00 입니다.
""".encode()
    loaded = [load_upload(UploadFile("doc-1", "rfq.md", "markdown", first)),
              load_upload(UploadFile("doc-2", "schedule.md", "markdown", second))]
    assert not any(s["chunk_id"].endswith("#header") for s in upload_sources(loaded))
    sources = upload_sources(loaded, {"doc-1": first, "doc-2": second})        # 서버(sources.collect)와 같은 꼴
    headers = [s for s in sources if s["chunk_id"].endswith("#header")]
    assert [h["locator"] for h in headers] == ["L1-L4", "L1-L4"] and "요청번호: REQ-9001" in headers[0]["text"]

    def parts(count):
        hits = search_rfq(sources, "견적 요청 VX-MP120 포장은?", embedder=HashEmbedder(), limit=4, codes=["vx-mp120"],
                          params=RetrieverParams(chunk_size=700, per_document=0, header_chunks=count))
        return [h["members"][0]["part"] for h in hits]

    assert parts(0) == ["body", "body"]                                   # 기본값 — 머리말은 고르지 않는다
    assert sorted(parts(1)) == ["body", "body", "header"] and parts(2).count("header") == 2
    assert load_settings(env={}).rfq.header_chunks == 0


def test_registration_keeps_the_numbers_written_in_a_document_header():
    from optidocu.a_pipeline.history_sources import _file_records

    reply = """# 품질 검토회신

| 항목 | 내용 |
| --- | --- |
| 문서번호·개정 | H07-QA / 01 |
| 요청번호·개정 | REQ-V-2025-0007 / 01 |
| 대상 | L01 · VX-MP120 · DWG-VX-MP120/B |
| 작성자·역할 | 품질팀 |
| 작성·발행 | 2025-03-26T15:30:00+09:00 |

## 검토

버 검사는 전수로 하고 성적서를 붙였다.
""".encode()
    records = _file_records(reply, {"source": "H07-QA.md", "doc_id": "H07-QA", "revision": "01", "kind": "historical_reply",
                                    "case_id": "H07", "available_at": "2025-06-01T00:00:00+09:00"})
    assert records and all({"req-v-2025-0007", "h07-qa"} <= set(r.codes) for r in records)
    assert all("REQ-V-2025-0007" not in r.passage for r in records)          # 검색 글 · 임베딩은 그대로다
    assert {r.issued for r in records} == {"2025-03-26"}                       # 표로 된 머리말의 작성 · 발행일도 남긴다


def test_vector_cache_embeds_each_text_once(tmp_path):
    class Counting(HashEmbedder):
        calls = 0

        def encode(self, texts, *, query=False):
            Counting.calls += len(texts)
            return super().encode(texts, query=query)

    cache = VectorCache(tmp_path / "v.sqlite3", Counting())
    first, embedded = cache.encode(["가나다", "라마바", "가나다"])
    assert embedded == 2 and first[0] == first[2] and Counting.calls == 2
    again, embedded = VectorCache(tmp_path / "v.sqlite3", Counting()).encode(["라마바", "가나다", "사아자"])
    assert embedded == 1 and Counting.calls == 3                                       # 저장된 벡터는 다시 만들지 않는다
    assert [round(v, 6) for v in again[1]] == [round(v, 6) for v in first[0]]


# ── 범위마다 다른 입력 · 출처가 남는 답 ─────────────────────────────────────────────────────────────

def test_history_scope_keeps_the_previous_input_shape(index):
    client = Scripted(lambda p: {"findings": [{"sentence_ids": [next(s["id"] for s in p["sentences"] if "50개" in s["text"])],
                                               "text": "박스당 50개입니다."}], "premise_ok": True, "status": "answered"})
    result = ask(question="표준 포장은 박스당 몇 개인가요?", company="가상전자", division="모듈사업부", index=index,
                 client=client, now=NOW, names=NAMES, rfq={"intake_id": "x", "sources": rfq_sources()}, scope="history")
    stage, instruction, payload = client.inputs[-1]
    assert stage == "B.answer" and instruction == A.INSTRUCTION and set(payload) == {"question", "as_of", "sentences"}
    assert result["scope"] == "history" and result["status"] == "answered"
    assert [c["origin"] for c in result["citations"]] == ["history"] and "40개" not in json.dumps(payload, ensure_ascii=False)
    assert all(r["origin"] == "history" for r in result["retrieved"]) and result["retrieval"]["top_k"] == {"history": 6, "rfq": 0}


def test_rfq_scope_reads_only_the_current_rfq(index, tmp_path):
    def reply(payload):
        return scoped([{"sentence_ids": [pick(payload, "current_rfq", "박스당 40개")], "text": "박스당 40개이며 혼합은 금지입니다."}])
    client = Scripted(reply)
    result = ask(question="포장은 박스당 몇 개인가요?", company="가상전자", division="모듈사업부", index=index, client=client,
                 now=NOW, names=NAMES, rfq={"intake_id": "x", "as_of": "2026-11-20T00:00:00+00:00", "sources": rfq_sources()},
                 scope="rfq", cache=VectorCache(tmp_path / "v.sqlite3", HashEmbedder()))
    stage, instruction, payload = client.inputs[-1]
    assert stage == "B.answer.rfq" and instruction == A.RFQ_INSTRUCTION and "history" not in payload
    assert all(s["id"].startswith("R") for s in payload["current_rfq"]["sentences"])
    assert "50개" not in json.dumps(payload, ensure_ascii=False)                         # 과거 업무 이력은 한 글자도 넘기지 않는다
    assert result["status"] == "answered" and result["scope_label"] == "현재 RFQ"
    citation, = result["citations"]
    assert citation["origin"] == "current_rfq" and citation["kind_label"] == "현재 RFQ"
    assert citation["document_id"] == "doc-1" and citation["filename"] == "request.md"
    assert citation["origins"][0]["kind"] == "lines" and citation["place"] == citation["origins"][0]["lines"]
    assert citation["quotes"] == ["요구번호: R03 · 분야: 포장 · 요구: 박스당 40개 · 혼합 금지"]
    assert result["key_citation"] == {"n": 1, "quote": citation["quotes"][0]}
    assert result["findings"][0]["origins"] == ["current_rfq"] and result["notice"] is None
    assert all(r["origin"] == "current_rfq" for r in result["retrieved"])


def test_both_scope_passes_two_labelled_groups_and_one_answer(index):
    def reply(payload):
        r, h = pick(payload, "current_rfq", "무도금"), pick(payload, "history", "외주")
        return scoped([{"sentence_ids": [h], "text": "과거에는 도금 공정을 외주로 처리했습니다."},
                       {"sentence_ids": [r, h], "text": "이번 RFQ 는 무도금이라 과거의 외주 도금과 조건이 다릅니다."},
                       {"sentence_ids": [r], "text": "이번 RFQ 의 표면 요구는 무도금 · 방청유 도포입니다."}],
                      key_sentence_id=r)
    client = Scripted(reply)
    result = ask(question="도금은 어떻게 처리하나요?", company="가상전자", division="모듈사업부", index=index, client=client,
                 now=NOW, names=NAMES, rfq={"intake_id": "x", "sources": rfq_sources()}, scope="both")
    stage, instruction, payload = client.inputs[-1]
    assert stage == "B.answer.both" and instruction == A.BOTH_INSTRUCTION
    assert all(s["id"].startswith("R") for s in payload["current_rfq"]["sentences"])
    assert all(s["id"].startswith("H") for s in payload["history"]["sentences"])
    assert "생산기술팀" not in json.dumps(payload, ensure_ascii=False)                  # 이름 가림은 두 묶음 모두
    # 한 답 안에서 현재 RFQ → 둘을 견준 내용 → 과거 업무 이력 차례 · 답마다 출처가 남는다
    assert [f["origins"] for f in result["findings"]] == [["current_rfq"], ["current_rfq", "history"], ["history"]]
    origins = {c["n"]: c["origin"] for c in result["citations"]}
    assert set(origins.values()) == {"current_rfq", "history"}
    assert result["citations"][result["key_citation"]["n"] - 1]["origin"] == "current_rfq"
    assert "그때의 사례" in result["notice"] and result["retrieval"]["top_k"] == {"history": 3, "rfq": 6}
    assert {r["origin"] for r in result["retrieved"]} == {"current_rfq", "history"}


def test_both_scope_picks_sentences_by_the_question_not_by_the_rfq_own_numbers(index):
    """RFQ 자체의 품번 · 요청번호가 적힌 줄(머리 · 가격 요청)이 질문이 묻는 요구 줄을 밀어내지 않는다."""
    client = Scripted(lambda payload: scoped([]))
    ask(question="포장 요구는 무엇이고 과거에는 어떻게 했나요?", company="가상전자", division="모듈사업부", index=index,
        client=client, now=NOW, names=NAMES, rfq={"intake_id": "x", "sources": rfq_sources()}, scope="both",
        settings=merge(QaSettings(), {"mixed_seats": 2, "selector": "lexical"}))
    payload = client.inputs[-1][2]
    current = [s["text"] for s in payload["current_rfq"]["sentences"]]
    assert len(current) == 1 and "박스당 40개" in current[0], current
    assert any("박스당 50개" in s["text"] for s in payload["history"]["sentences"])


def test_both_scope_drops_an_answer_whose_slot_and_evidence_disagree(index):
    """이번 RFQ 의 요구를 과거 이력 문장으로 말한 답(칸은 current_rfq · 근거는 H)은 버린다 — 출처 표지가 거짓이 되지 않게."""
    def reply(payload):
        r, h = pick(payload, "current_rfq", "박스당 40개"), pick(payload, "history", "박스당 50개")
        return {"current_rfq": [{"sentence_ids": [h], "text": "이번 포장 요구는 박스당 50개입니다."},
                                {"sentence_ids": [r], "text": "이번 포장 요구는 박스당 40개 · 혼합 금지입니다."}],
                "history": [{"sentence_ids": [r], "text": "과거에는 박스당 40개로 했습니다."},
                            {"sentence_ids": [h], "text": "회사 표준 포장은 박스당 50개입니다."}],
                "comparison": [{"sentence_ids": [h], "text": "표준은 박스당 50개입니다."},
                               {"sentence_ids": [r, h], "text": "표준은 박스당 50개인데 이번 요구는 40개입니다."}],
                "key_sentence_id": r, "on_topic": True, "premise_ok": True, "status": "answered"}
    result = ask(question="이번 포장 요구는 표준 포장과 무엇이 다른가요?", company="가상전자", division="모듈사업부", index=index,
                 client=Scripted(reply), now=NOW, names=NAMES, rfq={"intake_id": "x", "sources": rfq_sources()}, scope="both")
    texts = [f["text"] for f in result["findings"]]
    assert texts == ["이번 포장 요구는 박스당 40개 · 혼합 금지입니다.", "표준은 박스당 50개인데 이번 요구는 40개입니다.",
                     "표준은 박스당 50개입니다.", "회사 표준 포장은 박스당 50개입니다."]
    assert [f["origins"] for f in result["findings"]] == [["current_rfq"], ["current_rfq", "history"], ["history"], ["history"]]
    misplaced = [d["text"] for d in result["dropped"] if d["reason"] == A.MISPLACED]
    assert misplaced == ["이번 포장 요구는 박스당 50개입니다.", "과거에는 박스당 40개로 했습니다."]


def test_both_scope_repairs_a_citation_inside_its_own_source(index):
    """이번 RFQ 칸의 답이 수치가 없는 R 문장을 인용했을 때, 그 수치를 가진 R 문장이 하나면 보탠다 — 과거 이력 문장에 같은 수치가 있어도."""
    idx = index
    idx.register("가상전자", "모듈사업부", [record("PK-04", "예전 포장은 박스당 40개로 했다.", revision="A",
                                                    start="2025-01-01T00:00:00+09:00")])
    def reply(payload):
        other = next(s["id"] for s in payload["current_rfq"]["sentences"] if "박스당 40개" not in s["text"])
        h = pick(payload, "history", "박스당 40개")
        return {"on_topic": True, "current_rfq": [{"sentence_ids": [other], "text": "이번 포장 요구는 박스당 40개 · 혼합 금지입니다."}],
                "history": [{"sentence_ids": [h], "text": "예전에는 박스당 40개로 했습니다."}], "comparison": [],
                "key_sentence_id": h, "premise_ok": True, "status": "answered"}
    result = ask(question="이번 포장 요구와 예전 포장은 어떻게 되나요?", company="가상전자", division="모듈사업부", index=idx,
                 client=Scripted(reply), now=NOW, names=NAMES, rfq={"intake_id": "x", "sources": rfq_sources()}, scope="both")
    first = result["findings"][0]
    assert first["origins"] == ["current_rfq"] and any("박스당 40개" in q for q in first["quotes"]), result
    assert not any(d["text"].startswith("이번 포장 요구") for d in result["dropped"])


def test_both_scope_finds_history_of_the_same_item_through_the_rfq_codes(index):
    # 질문에는 품번이 없다 — 이번 RFQ 의 품번(VX-MP120)으로 같은 품목의 과거 회신이 과거 업무 이력 묶음에 들어온다
    client = Scripted(lambda p: scoped([{"sentence_ids": [p["history"]["sentences"][0]["id"]], "text": "과거에 외주로 처리했습니다."}]))
    ask(question="이 품목은 과거에 어떻게 처리했나요?", company="가상전자", division="모듈사업부", index=index, client=client,
        now=NOW, names=NAMES, rfq={"intake_id": "x", "sources": rfq_sources()}, scope="both")
    history = client.inputs[-1][2]["history"]["sentences"]
    assert any("vx-mp120" in s["text"].casefold() for s in history)


def test_both_scope_without_related_history_says_so(tmp_path):
    empty = HistoryIndex(tmp_path / "e.sqlite3", embedder=HashEmbedder())
    empty.register("가상전자", "모듈사업부", [record("GA-01", "사무실 출입증은 총무팀에서 발급한다.")])
    client = Scripted(lambda p: scoped([{"sentence_ids": [pick(p, "current_rfq", "회신 기한")], "text": "2026-12-10 17:00 까지입니다."}]))
    result = ask(question="회신 기한은 언제인가요?", company="가상전자", division="모듈사업부", index=empty, client=client,
                 now=NOW, rfq={"intake_id": "x", "sources": rfq_sources()}, scope="both")
    assert client.inputs[-1][2]["history"] == {"sentences": []}
    assert result["status"] == "answered" and ONLY_RFQ in result["notice"]


def test_rfq_scope_passes_ranked_chunks_even_without_a_shared_word(index):
    # 질문 낱말이 RFQ 원문에 없어도 검색 순위가 높은 조각은 넘긴다 — 관계없는 질문은 모델의 on_topic 으로 거른다
    def reply(payload):
        first = payload["current_rfq"]["sentences"][0]["id"]
        return scoped([{"sentence_ids": [first], "text": "요청 내용입니다."}], on_topic=False)
    client = Scripted(reply)
    off = ask(question="오늘 점심 뭐 먹을까?", company="가상전자", division="모듈사업부", index=index, client=client, now=NOW,
              rfq={"intake_id": "x", "sources": rfq_sources()}, scope="rfq")
    assert len(client.inputs) == 1 and off["status"] == "insufficient_evidence" and off["retrieved"]
    assert "현재 RFQ 문서" in off["notice"] and off["dropped"][0]["reason"].startswith("질문이 이 RFQ")
    assert any("그대로 근거 후보" in note for note in off["interpretation"]["notes"])
    on = ask(question="간단히 알려 주세요", company="가상전자", division="모듈사업부", index=index, now=NOW,
             client=Scripted(lambda p: scoped([{"sentence_ids": [p["current_rfq"]["sentences"][0]["id"]],
                                                "text": "다음 기간 가격 견적 요청입니다."}])),
             rfq={"intake_id": "x", "sources": rfq_sources()}, scope="rfq")
    assert on["status"] == "answered" and on["citations"][0]["origin"] == "current_rfq"


def test_topic_is_judged_first_only_when_the_question_touches_nothing(index):
    """질문 낱말이 근거에 닿으면 답부터 쓰는 틀로, 하나도 닿지 않으면 관계 판단(on_topic)이 첫 칸인 틀로 묻는다.

    닿은 질문에까지 먼저 판단하게 하면 작은 모델이 멀쩡한 질문(번역한 낱말이 원문에 닿는 영어 질문)의 답을 비운다(실측).
    """
    def first(scope, question):
        client = Scripted(lambda p: scoped([]))
        ask(question=question, company="가상전자", division="모듈사업부", index=index, client=client, now=NOW,
            rfq={"intake_id": "x", "sources": rfq_sources()}, scope=scope)
        schema, instruction = client.schemas[-1], client.inputs[-1][1]
        return next(iter(schema.model_json_schema()["properties"])), "먼저 on_topic" in instruction
    assert first("rfq", "회신 기한은 언제인가요?") == ("findings", False)
    assert first("rfq", "오늘 점심 뭐 먹을까?") == ("on_topic", True)
    assert first("both", "회신 기한은 언제인가요?") == ("current_rfq", False)
    assert first("both", "오늘 점심 뭐 먹을까?") == ("on_topic", True)


def test_rfq_scope_drops_values_that_the_rfq_does_not_state(index):
    client = Scripted(lambda p: scoped([{"sentence_ids": [pick(p, "current_rfq", "목표단가")], "text": "목표단가는 330원입니다."}]))
    result = ask(question="고객 목표단가는 얼마인가요?", company="가상전자", division="모듈사업부", index=index, client=client,
                 now=NOW, rfq={"intake_id": "x", "sources": rfq_sources()}, scope="rfq")
    assert result["status"] == "insufficient_evidence" and result["dropped"][0]["reason"].startswith("근거 문장에 없는 수치")
    wrong = Scripted(lambda p: scoped([{"sentence_ids": [pick(p, "current_rfq", "박스당 40개")], "text": "박스당 40개입니다."}]))
    result = ask(question="포장이 박스당 60개라고 들었는데 맞죠?", company="가상전자", division="모듈사업부", index=index,
                 client=wrong, now=NOW, rfq={"intake_id": "x", "sources": rfq_sources()}, scope="rfq")
    assert result["status"] == "premise_conflict" and "60" not in result["answer"]      # 틀린 전제는 RFQ 의 값으로 바로잡는다


def test_rfq_scope_without_readable_text_does_not_call_the_model(index):
    client = Scripted(lambda p: scoped([]))
    result = ask(question="회신 기한은?", company="가상전자", division="모듈사업부", index=index, client=client, now=NOW,
                 rfq={"intake_id": "x", "sources": []}, scope="rfq")
    assert result["status"] == "insufficient_evidence" and client.inputs == [] and "원문이 없습니다" in result["notice"]


def test_default_scope_with_an_rfq_is_the_current_rfq(index):
    client = Scripted(lambda p: scoped([{"sentence_ids": [pick(p, "current_rfq", "회신 기한")], "text": "2026-12-10 17:00 까지입니다."}]))
    result = ask(question="회신 기한은 언제인가요?", company="가상전자", division="모듈사업부", index=index, client=client,
                 now=NOW, rfq={"intake_id": "x", "sources": rfq_sources()})
    assert result["scope"] == "rfq" and result["interpretation"]["scope"] == "rfq"
    both = ask(question="회신 기한은 언제인가요?", company="가상전자", division="모듈사업부", index=index, client=client,
               now=NOW, rfq={"intake_id": "x", "sources": rfq_sources()}, settings=QaSettings(default_scope="both"))
    assert both["scope"] == "both"


def test_sentence_budget_is_shared_between_the_two_groups(index):
    client = Scripted(lambda p: scoped([]))
    ask(question="포장 도금 소재 표면 일정 수량 요구를 알려 주세요", company="가상전자", division="모듈사업부", index=index,
        client=client, now=NOW, rfq={"intake_id": "x", "sources": rfq_sources()}, scope="both",
        settings=QaSettings(mixed_seats=4, selector="lexical"))
    payload = client.inputs[-1][2]
    assert len(payload["current_rfq"]["sentences"]) + len(payload["history"]["sentences"]) <= 4
    assert len(payload["current_rfq"]["sentences"]) >= 2 and payload["history"]["sentences"]


def test_input_budget_counts_the_masked_text(index):
    index.register("동진", "소재", [
        record("운송", "납품은 " + "동진 " * 61 + "확정. 납품은 내일입니다.")
    ])
    client = Scripted(lambda payload: scoped([]))
    ask(question="납품은 언제인가요?", company="동진", division="소재", index=index, client=client, now=NOW,
        scope="history", names=["동진"], settings=QaSettings(selector="fusion", budget_chars=240))
    sentences = client.inputs[-1][2]["sentences"]
    assert [s["text"] for s in sentences] == ["납품은 내일입니다."]
    assert sum(len(row["text"]) for row in sentences) <= 240
