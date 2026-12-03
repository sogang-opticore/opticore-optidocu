"""B 파이프라인(질의응답) — 해석 · 근거 문장 · 검증 · 상태 판정. 모델과 임베딩은 가짜다."""
import hashlib
import math
import random
from datetime import datetime, timezone

import pytest

from optidocu.a_pipeline.history import HistoryIndex
from optidocu.a_pipeline.retrieval import terms
from optidocu.b_pipeline import answer as A
from optidocu.b_pipeline.interpret import date_in_question, interpret, language
from optidocu.b_pipeline.service import Masker, Options, ask
from optidocu.llm import LLMConfig, ModelError

NOW = datetime(2026, 11, 25, 3, 0, tzinfo=timezone.utc)


class HashEmbedder:
    """낱말 해시로 만든 384 차원 벡터 — 같은 낱말이 많을수록 가깝다(시험용)."""
    signature = "hash-embedder-1"

    def encode(self, texts, *, query=False):
        out = []
        for text in texts:
            vector = [0.0] * 384
            for term, count in terms(text).items():
                vector[int(hashlib.md5(term.encode()).hexdigest(), 16) % 384] += count
            norm = math.sqrt(sum(v * v for v in vector)) or 1.0
            out.append([v / norm for v in vector])
        return out


def record(doc_id, text, *, kind="company_document", revision="1", case_id="", department="", title="",
           available="2026-01-01T00:00:00+09:00", start=None, end=None, locator="L1"):
    row = {"kind": kind, "doc_id": doc_id, "revision": revision, "source": f"{doc_id}.md", "locator": locator,
           "text": text, "title": title or doc_id, "department": department, "case_id": case_id,
           "available_at": available}
    if kind == "company_document":
        row["scope_kind"] = "company_wide"
        row["effective_from"] = start
        row["effective_until"] = end
    return row


@pytest.fixture
def index(tmp_path):
    idx = HistoryIndex(tmp_path / "h.sqlite3", embedder=HashEmbedder())
    idx.register("가상전자", "모듈사업부", [
        record("QS-12", "초도품 치수검사 시편은 로트당 3개로 한다.", revision="B", start="2025-01-01T00:00:00+09:00",
               end="2026-03-01T00:00:00+09:00", available="2025-01-01T00:00:00+09:00"),
        record("QS-12", "초도품 치수검사 시편은 로트당 5개로 한다. 검사 성적서는 출하 3영업일 전까지 제출한다.",
               revision="C", start="2026-03-01T00:00:00+09:00", available="2026-02-15T00:00:00+09:00"),
        record("H07-ENG", "생산기술팀은 도금 공정을 외주로 처리하며 사내 도금 설비는 없다고 회신했다.",
               kind="historical_reply", case_id="H07", department="생산기술팀", available="2025-06-01T00:00:00+09:00"),
        record("H07-ASSIGN", "H07 도금 사양 검토는 생산기술팀이 주관하고 품질팀이 협조했다.", kind="assignment",
               case_id="H07", department="생산기술팀", available="2025-06-01T00:00:00+09:00"),
    ])
    return idx


class Scripted:
    """단계마다 정해 둔 답을 내는 가짜 모델. 받은 입력을 기록한다."""

    def __init__(self, answer=None, terms_reply=None, fail=()):
        self.config = LLMConfig("local", "http://127.0.0.1:9/v1", "fake")
        self.trace, self.inputs = [], []
        self.answer, self.terms_reply, self.fail = answer, terms_reply, set(fail)

    def complete(self, stage, instruction, payload, schema, *, preamble=""):
        self.inputs.append((stage, payload))
        if stage in self.fail:
            self.trace.append({"stage": stage, "status": "error"})
            raise ModelError("가짜 모델 오류")
        self.trace.append({"stage": stage, "status": "ok"})
        if stage == "B.interpret":
            reply = self.terms_reply.pop(0) if isinstance(self.terms_reply, list) else self.terms_reply
            return schema.model_validate({"translation": "", **(reply or {"keywords": [], "topic": "other"})})
        reply = self.answer(payload) if callable(self.answer) else self.answer
        return schema.model_validate(reply)


def sid(payload, needle):
    return next(s["id"] for s in payload["sentences"] if needle in s["text"])


def test_language_dates_and_codes():
    assert language("초도품 시편은 몇 개?") == "ko"
    assert language("How many samples per lot?") == "en"
    assert language("INTAKE-LOC에서 지난달 물량을 왜 나눠 받았나요?") == "ko"
    assert language("주문 변경 뒤의 검토 순서에서 inspection은 어디에 들어가나요?") == "ko"
    assert language("Which QA-RECV delivery is scheduled for Tuesday?") == "en"
    assert language("QS-12 기준의 sample 수량 requirement 는?") == "mixed"
    assert date_in_question("2025년 6월 기준 시편 수는?").date().isoformat() == "2025-06-30"
    assert date_in_question("2025-02-10 에 적용된 기준").date().isoformat() == "2025-02-10"
    assert date_in_question("현재 2025년 기준") is None                # 「현재」가 있으면 지금
    reading = interpret("QS-12/C 개정의 시편 수는? 2026년 2월 기준", now=NOW)
    assert reading.as_of_source == "question" and reading.as_of.startswith("2026-02-28")
    assert "qs-12" in reading.codes


def test_keywords_drop_invented_numbers_and_survive_model_failure():
    client = Scripted(terms_reply={"translation": "초도품 시편은 몇 개인가요?", "keywords": ["초도품 검사", "시편 7개", "샘플"],
                                   "topic": "company_rule"})
    reading = interpret("How many first-article samples?", now=NOW, client=client)
    assert reading.keywords == ["초도품 검사", "샘플"] and reading.topic == "company_rule"
    assert reading.translation == "초도품 시편은 몇 개인가요?"
    invented = interpret("How many samples?", now=NOW, client=Scripted(terms_reply={
        "translation": "시편은 7개인가요?", "keywords": ["시편"], "topic": "other"}))
    assert invented.translation == ""                                      # 질문에 없는 수치가 생긴 번역은 버린다
    failed = interpret("How many samples?", now=NOW, client=Scripted(fail={"B.interpret"}))
    assert failed.keywords == [] and failed.notes
    korean = Scripted()
    assert interpret("시편 수는?", now=NOW, client=korean).translation == "" and korean.inputs == []   # 문서 언어는 규칙만


def test_masker_keeps_identity_and_word_boundaries():
    masker = Masker(["가상전자", "A", "품질팀"])                 # 회사 · 사업부(한 글자 — 가리지 않음) · 부서
    masked = masker.mask("가상전자 품질팀이 A-ENG 와 품질팀장에게")
    assert masked == "[회사] [부서 1]이 A-ENG 와 [부서 1]장에게"
    assert masker.unmask(masked) == "가상전자 품질팀이 A-ENG 와 품질팀장에게"
    assert Masker(["회사", "부", "QA"]).mask("QA-12 QA팀") == "QA-12 [부서 1]팀"   # 번호 안의 같은 글자는 그대로
    # 이름만 바꾼 두 회사는 같은 자리표 — 길이가 달라도 설정 차례로 번호를 준다
    one = Masker(["다온정밀", "부품사업부", "생산기술팀", "영업팀"]).mask("다온정밀 생산기술팀 · 영업팀")
    two = Masker(["라온포장", "용기사업부", "공정개발부", "고객지원부"]).mask("라온포장 공정개발부 · 고객지원부")
    assert one == two == "[회사] [부서 1] · [부서 2]"


def test_sentence_numbering_ignores_retrieval_order():
    passages = [{"evidence_id": f"E{i}", "kind": "company_document", "doc_id": d, "revision": "1", "case_id": "",
                 "locator": "L1", "title": d, "text": t}
                for i, (d, t) in enumerate([("B", "시편은 5개다. 성적서를 낸다."), ("A", "시편 검사는 품질이 한다."),
                                            ("C", "포장은 50개 단위다.")])]
    base = A.sentences(passages, "시편 검사", [])
    for seed in range(5):
        shuffled = passages[:]
        random.Random(seed).shuffle(shuffled)
        assert [(s["id"], s["text"]) for s in A.sentences(shuffled, "시편 검사", [])] == [(s["id"], s["text"]) for s in base]


def test_verify_drops_values_absent_from_the_cited_sentence():
    provided = {"S1": {"text": "시편은 로트당 5개로 한다.", "source": "사내 문서 · QS-12 · 개정 C"},
                "S2": {"text": "성적서는 출하 3영업일 전까지 제출한다.", "source": "사내 문서 · QS-12"}}
    kept, dropped = A.verify([A.Finding(sentence_ids=["S1"], text="로트당 5개입니다."),
                              A.Finding(sentence_ids=["S1"], text="로트당 7개입니다."),
                              A.Finding(sentence_ids=["S9"], text="없는 근거"),
                              A.Finding(sentence_ids=["S2"], text="QS-3 에 따라 3영업일 전입니다.")], provided)
    assert [k["text"] for k in kept] == ["로트당 5개입니다."]
    reasons = [d["reason"] for d in dropped]
    assert reasons[0].startswith("근거 문장에 없는 수치") and reasons[1].startswith("없는 근거 문장")
    assert reasons[2].startswith("근거 문장에 없는 번호")
    assert A.numbers("2,000개 · 03월 · 1.50") == {"2000", "3", "1.5"}
    assert A.numbers("H07 사례 · QS-12 기준 · 15N · 1.6t") == {"15", "1.6"}          # 식별자 속 숫자는 값이 아니다


def test_answer_uses_only_effective_revision_and_quotes_verbatim(index):
    def reply(payload):
        return {"findings": [{"sentence_ids": [sid(payload, "5개")], "text": "로트당 5개입니다."}],
                "premise_ok": True, "status": "answered"}
    client = Scripted(reply, {"keywords": ["초도품", "치수검사", "시편"], "topic": "company_rule"})
    result = ask(question="초도품 치수검사 시편은 몇 개인가요?", company="가상전자", division="모듈사업부", index=index,
                 client=client, now=NOW, names=["가상전자", "모듈사업부", "생산기술팀", "품질팀"])
    assert result["status"] == "answered" and result["answer"] == "로트당 5개입니다. [1]"
    citation = result["citations"][0]
    assert citation["revision"] == "C" and citation["quotes"] == ["초도품 치수검사 시편은 로트당 5개로 한다."]
    sent = client.inputs[-1][1]
    assert not any("3개로" in s["text"] for s in sent["sentences"])          # 만료된 개정 B 는 보내지 않는다
    # 2026년 2월 기준이면 그때 효력이 있던 개정 B
    past = ask(question="2026년 2월 기준 초도품 치수검사 시편은 몇 개였나요?", company="가상전자", division="모듈사업부",
               index=index, now=NOW, client=Scripted(lambda p: {"findings": [{"sentence_ids": [sid(p, "3개")],
                                                                              "text": "로트당 3개였습니다."}],
                                                                "premise_ok": True, "status": "answered"}))
    assert past["citations"][0]["revision"] == "B"


def test_names_are_masked_before_the_model(index):
    client = Scripted({"findings": [], "premise_ok": True, "status": "insufficient_evidence"},
                      {"keywords": ["도금", "검토"], "topic": "past_case"})
    ask(question="생산기술팀이 도금 검토를 주관했나요?", company="가상전자", division="모듈사업부", index=index, client=client,
        now=NOW, names=["가상전자", "모듈사업부", "생산기술팀", "품질팀"])
    sent = str(client.inputs)
    assert "생산기술팀" not in sent and "품질팀" not in sent and "[부서" in sent


def test_false_premise_and_unanswerable_questions(index):
    def contradict(payload):
        return {"findings": [{"sentence_ids": [sid(payload, "외주")], "text": "도금은 외주로 처리하며 사내 설비가 없습니다."}],
                "premise_ok": False, "status": "premise_conflict"}
    result = ask(question="사내 도금 설비는 어떤 것을 쓰나요?", company="가상전자", division="모듈사업부", index=index,
                 client=Scripted(contradict, {"keywords": ["도금", "설비"], "topic": "company_rule"}), now=NOW)
    assert result["status"] == "premise_conflict" and "전제" in result["notice"]
    assert "과거 회신" in result["notice"]                                   # 과거 사례는 확약이 아님을 붙인다
    unanswerable = Scripted({"findings": [], "premise_ok": True, "status": "insufficient_evidence"},
                            {"keywords": ["점심", "메뉴"], "topic": "other"})
    gated = ask(question="오늘 점심 메뉴는 뭐예요?", company="가상전자", division="모듈사업부", index=index,
                client=unanswerable, now=NOW)
    assert gated["status"] == "insufficient_evidence" and gated["answer"] == ""
    assert unanswerable.inputs == []                    # 한국어 질문 · 겹치는 드문 낱말 없음 → 모델을 한 번도 부르지 않는다


def test_english_question_is_searched_and_judged_through_its_translation(index):
    def reply(payload):
        assert payload["question_translated"] == "도금은 어떻게 처리했나요?"
        return {"findings": [{"sentence_ids": [sid(payload, "외주")], "text": "Plating was outsourced."}],
                "premise_ok": True, "status": "answered"}
    client = Scripted(reply, {"translation": "도금은 어떻게 처리했나요?", "keywords": ["도금"], "topic": "past_case"})
    result = ask(question="How was plating handled?", company="가상전자", division="모듈사업부", index=index, client=client,
                 now=NOW, names=["가상전자", "모듈사업부", "생산기술팀", "품질팀"])
    assert result["status"] == "answered" and result["citations"][0]["doc_id"] == "H07-ENG"


def test_department_name_fragments_do_not_make_evidence_relevant(index):
    # 「품질」은 부서 이름(품질팀)에서만 겹친다 — 근거 있음으로 보지 않는다
    client = Scripted({"findings": [], "premise_ok": True, "status": "insufficient_evidence"})
    result = ask(question="품질 문화 행사는 언제인가요?", company="가상전자", division="모듈사업부", index=index,
                 client=client, now=NOW, names=["가상전자", "모듈사업부", "생산기술팀", "품질팀"])
    assert result["status"] == "insufficient_evidence" and client.inputs == []


def test_model_failure_returns_evidence_only(index):
    client = Scripted(fail={"B.answer"}, terms_reply={"keywords": ["시편"], "topic": "company_rule"})
    result = ask(question="시편 수는?", company="가상전자", division="모듈사업부", index=index, client=client, now=NOW)
    assert result["status"] == "evidence_only" and result["retrieved"] and not result["citations"]


def test_fabricated_number_turns_into_insufficient(index):
    client = Scripted(lambda p: {"findings": [{"sentence_ids": [sid(p, "5개")], "text": "로트당 9개입니다."}],
                                 "premise_ok": True, "status": "answered"},
                      {"keywords": ["시편"], "topic": "company_rule"})
    result = ask(question="시편은 로트당 9개 맞죠?", company="가상전자", division="모듈사업부", index=index, client=client,
                 now=NOW)
    assert result["status"] == "insufficient_evidence" and result["dropped"][0]["reason"].startswith("근거 문장에 없는 수치")
    loose = ask(question="시편은 로트당 9개 맞죠?", company="가상전자", division="모듈사업부", index=index, client=client,
                now=NOW, options=Options(verify_numbers=False, check_premise=False))
    assert loose["status"] == "answered"                                      # 대조를 끄면 지어낸 값이 통과한다(개선 전)


def test_asserted_quantity_that_evidence_contradicts_is_a_premise_conflict(index):
    from optidocu.b_pipeline.answer import asserted_numbers

    assert asserted_numbers("시편이 로트당 10개라고 들었는데 맞죠?") == {"10"}
    assert asserted_numbers("2025년 6월 기준 시편은 몇 개였나요?") == set()          # 날짜는 단정한 수량이 아니다
    assert asserted_numbers("리드타임이 30일이라고 들었는데 맞죠?") == {"30"}          # 기간(일)도 수량이다
    assert asserted_numbers("11월 30일까지 내나요? 3일자 공문 기준") == set()           # 달 · 날짜 · 「N일자」는 아니다
    client = Scripted(lambda p: {"findings": [{"sentence_ids": [sid(p, "5개")], "text": "로트당 5개입니다."}],
                                 "premise_ok": True, "status": "answered"},
                      {"keywords": ["시편"], "topic": "company_rule"})
    result = ask(question="시편은 로트당 9개라고 들었는데 맞죠?", company="가상전자", division="모듈사업부", index=index,
                 client=client, now=NOW)
    assert result["status"] == "premise_conflict" and result["answer"].startswith("로트당 5개")


def test_content_terms_drop_particles_endings_and_question_words():
    from optidocu.b_pipeline.interpret import content_terms

    assert content_terms("회사 주차장에는 차를 몇 대까지 세울 수 있나요?") == {"~회사", "~주차", "~차장", "~세울"}
    assert content_terms("과거에 뚜껑 인쇄는 어떻게 처리했나요?") == {"~뚜껑", "~인쇄", "~처리"}
    assert "qs-12/c" in content_terms("QS-12/C 기준") and "~기준" not in content_terms("QS-12/C 기준")


def test_rare_terms_decide_relevance_not_common_endings(index):
    hits = index.passages("가상전자", "모듈사업부", "회사 주차장에는 차를 몇 대까지 세울 수 있나요?",
                          as_of=NOW, lexical_terms={"~회사", "~주차", "~차장", "~세울"})
    assert all(not h["salient"] for h in hits)
    hits = index.passages("가상전자", "모듈사업부", "도금은 어떻게 처리했나요?", as_of=NOW, lexical_terms={"~도금", "~처리"})
    assert any("~도금" in h["salient"] for h in hits)


def test_answer_citing_an_unrelated_sentence_is_dropped(index):
    # 근거 있음 판정은 통과(「도금」)했지만, 모델이 질문과 관계없는 문장(시편 기준)을 고른 경우
    client = Scripted(lambda p: {"findings": [{"sentence_ids": [s["id"] for s in p["sentences"] if "시편" in s["text"]][:1]
                                               or [p["sentences"][0]["id"]], "text": "관계없는 답"}],
                                 "premise_ok": True, "status": "answered"},
                      {"keywords": ["도금"], "topic": "past_case"})
    result = ask(question="도금은 어떻게 처리했나요?", company="가상전자", division="모듈사업부", index=index, client=client,
                 now=NOW)
    sent = client.inputs[-1][1]["sentences"]
    if any("시편" in s["text"] for s in sent):
        assert result["status"] == "insufficient_evidence"
        assert result["dropped"][-1]["reason"] == "질문과 관계없는 근거 문장입니다."


def test_answer_relation_ablation_reuses_identical_model_input(index):
    def answer(payload):
        return {"findings": [{"sentence_ids": [sid(payload, "성적서는 출하")], "text": "검사 성적서를 제출합니다."}],
                "premise_ok": True, "status": "answered"}

    results = []
    payloads = []
    for enabled in (True, False):
        client = Scripted(answer)
        result = ask(question="로트당 시편은 몇 개인가요?", company="가상전자", division="모듈사업부",
                     index=index, client=client, now=NOW, options=Options(answer_relation_check=enabled))
        payloads.append(client.inputs)
        results.append(result)
    assert payloads[0] == payloads[1]
    assert results[0]["status"] == "insufficient_evidence"
    assert results[0]["dropped"][0]["reason"] == "질문과 관계없는 근거 문장입니다."
    assert results[1]["status"] == "answered"


def test_title_only_sentence_is_not_evidence():
    passage = {"evidence_id": "E1", "kind": "historical_reply", "doc_id": "R", "revision": "1", "case_id": "",
               "locator": "L1", "title": "도금 사양 검토 회신", "text": "도금 사양 검토 회신"}
    body = {**passage, "evidence_id": "E2", "text": "도금은 외주로 처리한다."}
    assert [s["text"] for s in A.sentences([passage, body], "도금 사양", [])] == ["도금은 외주로 처리한다."]


def test_negated_premise_and_date_in_source_label():
    sentences = [{"id": "S1", "text": "생산기술팀은 도금 공정을 외주로 처리하며 사내 도금 설비는 없다고 회신했다.", "source": "과거 회신"},
                 {"id": "S2", "text": "외주 도금 리드타임은 7일이다.", "source": "과거 회신"}]
    assert A.negated_premise("사내 도금 설비로 도금할 때 리드타임은 며칠인가요?", sentences)["id"] == "S1"
    assert A.negated_premise("외주 도금 리드타임은 며칠인가요?", sentences) is None
    mobile = [{"id": "S1", "text": "개발1팀은 모바일 앱 개발을 외부에 맡기며 사내 모바일 개발 인력은 없다고 회신했다.", "source": ""}]
    assert A.negated_premise("모바일 기능 검토는 어느 부서가 주관했나요?", mobile) is None      # 머리 낱말 「인력」이 없다
    assert A.negated_premise("사내 모바일 개발 인력은 몇 명인가요?", mobile)["id"] == "S1"
    provided = {"S1": {"text": "외주 인쇄를 맡긴다.", "source": "과거 회신 · 2025-05-20",
                       "passage": {"doc_id": "C04-REPLY", "revision": "1", "case_id": "C04"}}}
    kept, dropped = A.verify([A.Finding(sentence_ids=["S1"], text="리드타임은 5일이다.")], provided)
    assert not kept and dropped[0]["reason"].startswith("근거 문장에 없는 수치")      # 출처의 날짜(05)는 근거가 아니다


def test_false_premise_is_reported_even_when_the_model_answers(index):
    client = Scripted(lambda p: {"findings": [{"sentence_ids": [sid(p, "외주로")], "text": "외주로 처리합니다."}],
                                 "premise_ok": True, "status": "answered"})
    result = ask(question="사내 도금 설비로 처리할 때 담당은 누구인가요?", company="가상전자", division="모듈사업부",
                 index=index, client=client, now=NOW)
    assert result["status"] == "premise_conflict"
    assert any("사내 도금 설비는 없다" in q for c in result["citations"] for q in c["quotes"])   # 바로잡는 근거가 인용에


def test_model_premise_flag_needs_a_contradicting_answer():
    kept = [{"text": "인수 시험은 회귀 시험 120건을 수행한다.", "sentence_ids": ["S1"], "quotes": ["회귀 시험 120건"]}]
    flagged = A.Answer(findings=[], premise_ok=False, status="premise_conflict")
    assert A.decide(flagged, kept, question="회귀 시험은 몇 건인가요?", check_premise=True) == "answered"
    corrected = [{"text": "사내 도금 설비는 없고 외주로 처리한다.", "sentence_ids": ["S1"], "quotes": ["사내 설비는 없다"]}]
    assert A.decide(flagged, corrected, question="사내 도금 설비로 하나요?", check_premise=True) == "premise_conflict"
    unrelated = [{"text": "외주로 처리하며 사내 도금 설비는 없다.", "sentence_ids": ["S1"], "quotes": [""]}]
    assert A.decide(flagged, unrelated, question="도금 공정은 어떻게 처리했나요?", check_premise=True) == "answered"
    assert A.decide(flagged, kept, question="회귀 시험은 몇 건인가요?", check_premise=False) == "premise_conflict"


def test_case_number_digits_do_not_back_an_answer_value():
    provided = {"S1": {"text": "도금 공정을 외주로 처리한다.", "source": "",
                       "passage": {"doc_id": "H07-REPLY", "revision": "1", "case_id": "H07"}}}
    kept, dropped = A.verify([A.Finding(sentence_ids=["S1"], text="리드타임은 7일이다.")], provided)
    assert not kept                                                    # H07 의 7 은 근거가 아니다
    ok, _ = A.verify([A.Finding(sentence_ids=["S1"], text="H07 사례(개정 1)에서 외주로 처리했다.")], provided)
    assert ok                                                          # 사례 · 개정 번호를 부르는 것은 괜찮다


def test_citation_repair_adds_the_only_sentence_holding_the_missing_value():
    provided = {"S1": {"text": "도금 공정을 외주로 처리한다.", "source": ""},
                "S2": {"text": "외주 도금 리드타임은 7일이다.", "source": ""},
                "S3": {"text": "포장은 박스당 50개다.", "source": ""}}
    kept, _ = A.verify([A.Finding(sentence_ids=["S1"], text="외주로 처리하고 리드타임은 7일이다.")], provided)
    assert kept[0]["sentence_ids"] == ["S1", "S2"]
    twice = {**provided, "S4": {"text": "검사 성적서는 7일 안에 낸다.", "source": ""}}
    kept, dropped = A.verify([A.Finding(sentence_ids=["S1"], text="리드타임은 7일이다.")], twice)
    assert not kept and dropped                                        # 그 수치를 가진 문장이 둘이면 보정하지 않는다


def test_answers_are_asked_in_full_and_a_case_request_number_backs_its_citation():
    # 「짧은 답」을 문자 그대로 따라 조건 · 시각을 빼던 답을 막는다 — 다섯 지시문 모두(NUM5 기록 #36)
    for instruction in (A.INSTRUCTION, A.RFQ_INSTRUCTION, A.BOTH_INSTRUCTION, A.RFQ_INSTRUCTION_TOPIC_FIRST,
                        A.BOTH_INSTRUCTION_TOPIC_FIRST):
        assert "짧은 답" not in instruction and "빠짐없이" in instruction and "그대로 옮긴다" in instruction
        assert "모두 sentence_ids" in instruction and "질문에만 나오고" in instruction
    passage = {"kind": "historical_reply", "doc_id": "H07-CAP", "case_id": "H07", "case_request": "REQ-V-2025-0007"}
    assert "사례 H07(요청번호 REQ-V-2025-0007)" in A.source_label(passage)
    assert "요청번호" not in A.source_label({**passage, "case_request": None})
    finding = A.Finding(sentence_ids=["S1"], text="REQ-V-2025-0007 건의 운송은 20상자 1회였다.")
    provided = {"S1": {"text": "운송은 20상자 1회로 잡았다.", "source": "", "passage": passage}}
    assert A.verify([finding], provided)[0]                            # 인용한 사례의 요청번호는 근거다
    bare = {"S1": {**provided["S1"], "passage": {k: v for k, v in passage.items() if k != "case_request"}}}
    assert not A.verify([finding], bare, question="REQ-V-2025-0007 건의 운송은?")[0]   # 질문의 번호만으로는 아니다


def test_compressed_records_keep_values_written_after_code_like_heads():
    # 띄어쓰기 없이 줄여 쓴 기록 — 식별자처럼 보이는 머리(S1 · PK · QA) 뒤에 붙은 값도 근거다(실험 6, 기록 #25 · #26)
    assert A.numbers("S1왕복40,000원") == {"40000"}                  # 식별자는 영문 · 숫자로만 잇는다
    assert A.numbers("H07 사례 · QS-12 기준 · 15N · 1.6t") == {"15", "1.6"}
    assert A.evidence_numbers("최종QA18분·PK50분") >= {"18", "50"}
    assert "0" in A.evidence_numbers("DB추가격리0.15:56–16:06 QA")   # 「수.시각」은 나눠 읽는다
    assert A.evidence_numbers("검토량은 PR1,214·DB1,207·최종1,204.") >= {"1214", "1207", "1204"}   # 머리 + 천 단위 쉼표
    assert A.numbers("PR1,214") == A.evidence_numbers("PR1,214") == {"1214"}
    assert A.evidence_numbers("PK1,2개") == {"2"}                       # 두 값 사이의 쉼표로 12를 만들지 않는다
    assert A.evidence_numbers("격리0.15:56") == {"0", "15", "56"}
    assert A.numbers("QS-12 · B210") == set()
    assert A.numbers("통판 1매 / .9891kg") == {"1", "0.9891"} and A.numbers("Rev.2 기준") == set()   # 앞자리 0 생략
    assert A.numbers("11:20∼12:00,15:40") == {"11", "20", "12", "0", "15", "40"}   # 쉼표는 세 자리씩 끊길 때만 천 단위
    assert A.numbers("1,000+1,000 · 40,000원") == {"1000", "40000"}
    assert A.evidence_numbers("4월4일DB/FIN11:20∼12:00") >= {"4", "11", "20", "12", "0"}   # 머리 뒤에 붙은 시각
    assert A.evidence_numbers("4홀 PIN6.40/6.60 각 15/15") >= {"6.4", "6.6"}       # 식별자 안의 소수
    assert A.evidence_numbers("PR319→BR315→DB308→S1 307") >= {"319", "315", "308", "307"}   # 공정 흐름의 수량
    assert A.evidence_numbers("BR20→적합15+격리5") >= {"20", "15", "5"} and "1" not in A.evidence_numbers("S1 창구")
    timed = {"S1": {"text": "BR20→적합15+격리5,DB-01/FIN15:40–15:55준비15분,DB추가격리0.15:56", "source": ""}}
    kept, _ = A.verify([A.Finding(sentence_ids=["S1"], text="DB-01/FIN 에서 15:40–15:55 준비 뒤 추가 격리는 0이었다.")], timed)
    assert kept                                                        # 시각이 붙어 쓴 설비 번호(DB-01/FIN15:40)도 근거다
    assert "4.18" not in A.evidence_numbers("발행 2025.04.18") and "2" not in A.evidence_numbers("Rev.2")   # 날짜 · 개정은 아니다
    provided = {"S1": {"text": "4월15일 최종QA18분·PK50분. DB추가격리0.15:56–16:06 QA접촉10분.", "source": ""}}
    kept, dropped = A.verify([A.Finding(sentence_ids=["S1"], text="포장은 50분, 디버링 추가 격리는 0개였다.")], provided)
    assert kept and not dropped
    kept, dropped = A.verify([A.Finding(sentence_ids=["S1"], text="포장은 70분이었다.")], provided)
    assert not kept and dropped[0]["reason"].startswith("근거 문장에 없는 수치")      # 없는 값은 여전히 버린다


def test_premise_check_reads_the_same_compressed_quantity_as_citation_verification():
    answer = A.Answer(findings=[], premise_ok=True, status="answered")
    findings = [{"text": "포장은 50분입니다.", "quotes": ["PK50분"]}]
    assert A.decide(answer, findings, question="포장은 50분인가요?", check_premise=True) == "answered"
    assert A.decide(answer, findings, question="포장은 70분인가요?", check_premise=True) == "premise_conflict"


def test_an_unconfirmed_date_from_the_question_can_be_explicitly_denied():
    provided = {"S1": {"text": "C-HB110 B판 양산 착수일은 미정이다.", "source": ""}}
    asked = "C-HB110 B판 양산 착수일이 11월 7일이야?"
    finding = A.Finding(sentence_ids=["S1"], text="C-HB110 B판의 양산 착수일은 미정이며 11월 7일로 정해지지 않았습니다.")
    kept, dropped = A.verify([finding], provided)
    assert not kept                                                    # 질문을 주지 않으면 예전처럼 버린다
    kept, dropped = A.verify([finding], provided, question=asked)
    assert kept and not dropped                                        # 원문이 같은 품번의 날짜를 미정으로 둔다
    kept, _ = A.verify([A.Finding(sentence_ids=["S1"], text="양산 착수일은 12월 3일이다.")], provided, question=asked)
    assert not kept                                                    # 질문에도 근거에도 없는 값은 버린다


def test_a_header_part_grounds_an_answer_only_when_the_document_has_one_target_part():
    # 인용한 문서의 대상 품번이 하나면 그 품번을 답에 불러도 근거가 있다. 대상 품번이 여럿인데 인용 문장이 품번을 나누지 않으면
    # 버리지 않고 미확인으로 넘기고(service 가 원문과 대상 품번으로 다시 씀), 다른 품번의 행을 인용해 묻는 품번으로 단정한 답 ·
    # 질문에만 있는 품번은 버린다(PR #29 리뷰).
    asked = "H31 건에서 C-HB110 B는 상자당 몇 개로 포장했어?"
    finding = A.Finding(sentence_ids=["S1"], text="C-HB110 B는 상자당 50개로 포장했습니다.")
    two = "L01 / C-HB110 B · L02 / C-CP120 P0 / PRG-C-H1"

    def verified(target, sentence="상자당 50개로 BX-40 상자에 포장한다."):
        return A.verify([finding], {"S1": {"text": sentence, "source": "", "passage": {"target": target}}}, question=asked)[0]
    assert verified("PRG-C-H1 / C-HB110 B") == [{"text": finding.text, "sentence_ids": ["S1"]}]
    assert verified(two)[0]["unattributed"] == ["C-HB110 B", "C-CP120 P0"]
    assert not verified(two, "요청행: L02 · 품번: C-CP120 P0 · 상자당 수량: 50개")
    assert not verified("PRG-C-H1") and not verified("") and not verified("B-EM110/B · B-MP120/A")
    assert A.header_codes({"target": two}) == [] and A.header_codes({"target": "PRG-C-H1 / C-HB110 B"}) == ["prg-c-h1", "c-hb110"]
    assert A.target_parts("L01 · PRG-C-H1 · C-HB110 · DWG-C-HB110/B · LOT-H07-C110-B") == ["c-hb110"]


def test_question_tokens_do_not_ground_factual_claims():
    asked = "C-HB110 B판 양산 착수일이 11월 7일이야?"
    provided = {"S1": {"text": "양산 착수일은 미정이다.", "source": ""}}
    for text in (
        "양산 착수일은 11월 7일로 확정됐습니다.",
        "시제품 7개를 납품합니다.",
        "C-HB110 B판은 양산 가능합니다.",
        "C-HB110 B판의 양산 착수일은 11월 7일로 정해지지 않았습니다.",
        "착수일은 11월 7일로 정해지지 않았습니다. 시제품은 7개입니다.",
    ):
        kept, dropped = A.verify([A.Finding(sentence_ids=["S1"], text=text)], provided, question=asked)
        assert dropped and not kept, text
    finding = A.Finding(sentence_ids=["S1"], text="C-HB110 양산 착수일은 11월 7일입니다.")
    for code, expected in (("C-HB110", True), ("C-HB1100", False)):
        grounded = {"S1": {"text": f"{code} 양산 착수일은 11월 7일이다.", "source": ""}}
        kept, _ = A.verify([finding], grounded, question=asked)
        assert bool(kept) == expected


def test_compressed_source_does_not_ground_a_substring_of_its_quantity():
    provided = {"S1": {"text": "검토량 PR1,214", "source": ""}}
    for quantity, expected in (("1,214", True), ("214", False)):
        finding = A.Finding(sentence_ids=["S1"], text=f"검토량은 {quantity}개다.")
        kept, _ = A.verify([finding], provided)
        assert bool(kept) == expected


def test_translation_in_a_third_language_falls_back_to_a_glossary(index):
    from optidocu.b_pipeline.interpret import fits, interpret, keep_scripts

    assert fits("도금은 어떻게 처리했나요?", "ko") and fits("RFQ 담당 부서는?", "ko")
    assert not fits("哪个部门负责?", "ko") and not fits("Which department?", "ko") and not fits("도금 部门", "ko")
    assert keep_scripts("urgency 사고의 応答 시간", "ko", "en") == "urgency 사고의 시간"
    chinese = {"translation": "哪个部门负责材料变更审查?", "keywords": ["材料变更", "material change", "부서"], "topic": "past_case"}
    gloss = {"terms": [{"source": "material change", "target": "소재 변경"}, {"source": "review", "target": "검토"},
                       {"source": "lead", "target": "主管"}]}
    client = Scripted(terms_reply=[chinese, gloss])
    found = interpret("Which department led the material change review?", now=NOW, client=client)
    assert found.translation == "소재 변경 검토" and len(client.inputs) == 2 and found.notes
    assert found.keywords == ["material change", "부서", "소재 변경", "검토"]          # 한자 낱말은 검색어로 안 씀
    half = {"translation": "urgency incident의 첫 응답 시간은 quanto?", "keywords": ["응답 시간"], "topic": "company_rule"}
    client = Scripted(terms_reply=[half, {"terms": [{"source": "urgent incident", "target": "긴급 장애"}]}])
    found = interpret("What is the first response time for an urgent incident?", now=NOW, client=client)
    assert found.translation == "urgency incident의 첫 응답 시간은 quanto? 긴급 장애"   # 반쯤 옮긴 문장도 버리지 않는다
    korean = {"translation": "소재 변경 검토는 어느 부서가 주관했나요?", "keywords": ["소재 변경", "부서"], "topic": "past_case"}
    client = Scripted(terms_reply=[korean])
    assert interpret("Which department led the review?", now=NOW, client=client).notes == [] and len(client.inputs) == 1


def test_unmask_accepts_numbered_placeholders_without_brackets():
    from optidocu.b_pipeline.service import Masker

    masker = Masker(["가상전자", "모듈사업부", "생산기술팀", "품질팀"])
    assert masker.unmask("[부서 1]가 주관했다.") == "생산기술팀가 주관했다."
    assert masker.unmask("부서 1이 주관하고 부서 2가 협조했다.") == "생산기술팀이 주관하고 품질팀가 협조했다."
    assert masker.unmask("회사 기준 부서 12곳 · 부서 3") == "회사 기준 부서 12곳 · 부서 3"      # 보통 낱말 · 없는 번호는 그대로


def test_independent_findings_keep_their_own_relevant_citations(tmp_path):
    idx = HistoryIndex(tmp_path / "h.sqlite3", embedder=HashEmbedder())
    idx.register("제조", "구매", [
        record("입고", "주조품 입고 확인 절차는 담당자가 서명한다."),
        record("포장", "포장은 개별 상자를 쓴다."),
    ])

    def answer(payload):
        return {"findings": [{"sentence_ids": [s["id"]], "text": s["text"]} for s in payload["sentences"]],
                "premise_ok": True, "status": "answered"}

    result = ask(question="주조품 입고 확인 절차와 포장은 어떻게 하나요?", company="제조", division="구매",
                 index=idx, client=Scripted(answer), now=NOW)
    assert {c["doc_id"] for c in result["citations"]} == {"입고", "포장"}
