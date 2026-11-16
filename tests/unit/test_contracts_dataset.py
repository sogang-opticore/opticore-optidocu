"""공유판 데이터로 형식 검사 — 1.1.2 의 조각 묶음 72개 전부와, 개발용 근거답안 24세트(D01–D08 × 3시점)를 옮긴 결과.

숫자는 공유판 AUTO-RFQ-2026-11-05-r1 기준이다 — 데이터가 바뀌면 함께 고친다.
"""

import copy
import hashlib
import json
from collections import Counter

import pytest

from conftest import ROOT
from optidocu.contracts.common import in_effect
from optidocu.contracts.validate import check_against_chunks, check_against_root, check_data
from optidocu.ingestion.build import build_chunk_set, serialize
from optidocu.ingestion.packet import list_packets
from rubric_convert import convert, rubric_path

DEV = [(c, s) for c, s in list_packets(ROOT) if c.startswith("D")]


def test_every_chunk_set_of_the_72_packets_passes():
    packets = list_packets(ROOT)
    assert len(packets) == 72
    for case, stage in packets:
        cs, _ = build_chunk_set(ROOT, case, stage)
        rep = check_data(json.loads(serialize(cs)))
        assert rep.ok, (case, stage, rep.problems[:3])
        assert rep.model.contract_version == "0.2" and rep.model.packet_id == f"{case}-{stage}"


@pytest.fixture(scope="module")
def converted():
    out = {}
    for case, stage in DEV:
        cs, _ = build_chunk_set(ROOT, case, stage)
        out[(case, stage)] = (cs, convert(ROOT, case, stage, cs, hashlib.sha256(serialize(cs)).hexdigest()))
    return out


def test_development_rubrics_fit_packet_result(converted):
    assert len(converted) == 24
    totals = Counter()
    for (case, stage), (cs, data) in converted.items():
        rep = check_data(data)
        assert rep.ok, (case, stage, rep.problems[:3])
        result = rep.model
        assert check_against_chunks(result, cs) == [], (case, stage)
        assert check_against_root(result, ROOT) == [], (case, stage)
        totals.update(requirements=len(result.requirements), evidence=len(result.evidence),
                      claims=sum(len(d.claims) for d in result.drafts),
                      questions=sum(len(d.questions) for d in result.drafts),
                      not_in_effect=sum(e.in_effect is False for e in result.evidence))
        totals.update(f"status:{d.review_status}" for d in result.drafts)
        totals.update(f"form:{r.id_form}" for r in result.requirements)
        assert all(ec.literal_matches for c in result.checks for ec in c.evidence_checks)
    # 근거답안 D 24세트의 requirement_response_links 138개 = 요구 138 · 초안 138(요구 ID 는 모두 R01 꼴)
    assert totals["requirements"] == 138 and totals["form:numbered"] == 138
    assert sum(v for k, v in totals.items() if k.startswith("status:")) == 138
    assert totals["evidence"] > 0 and totals["claims"] > 0


def test_rubric_conversion_refuses_evaluation_cases():
    with pytest.raises(ValueError, match="평가용"):
        rubric_path(ROOT, "E01", "intake")


def _bad(converted, edit):
    cs, data = converted[("D01", "intake")]
    data = copy.deepcopy(data)
    edit(data)
    rep = check_data(data)
    if rep.ok:
        rep.problems = check_against_chunks(rep.model, cs) + check_against_root(rep.model, ROOT)
    return rep.problems


def _calc_claim(d):
    return next(c for dr in d["drafts"] for c in dr["claims"] if c["type"] == "계산파생")


@pytest.mark.parametrize("name,edit,where", [
    ("계산 없는 계산파생", lambda d: _calc_claim(d).update(calculation=None), "claims"),
    ("없는 근거 인용", lambda d: d["drafts"][0]["claims"][0]["evidence_ids"].append("EV-9999"), "(맨 위)"),
    ("인용 글 바꿔치기", lambda d: d["evidence"][0]["source"].update(literal=d["evidence"][0]["source"]["literal"] + " 확약"), "literal"),
    ("요구 ID 를 다른 행에", lambda d: d["requirements"][0].update(source=d["requirements"][1]["source"],
                                                              text=d["requirements"][1]["text"]), "requirements[0]"),
    ("효력 판정 뒤집기", lambda d: d["evidence"][0].update(in_effect=not d["evidence"][0]["in_effect"]), "(맨 위)"),
    ("패킷 밖 문서", lambda d: d["evidence"][0]["source"].update(
        doc={**d["evidence"][0]["source"]["doc"], "doc_revision": "9.9"}, chunk_ids=[]), "doc"),
    ("시각 시간대 UTC", lambda d: d.update(as_of="2025-10-01T00:00:00+00:00"), "as_of"),
    ("판 0.1", lambda d: d.update(contract_version="0.1"), "contract_version"),
    ("평가 분할로 속이기", lambda d: d.update(split="evaluation"), "(맨 위)"),
    ("초안 없는 요구에 점검", lambda d: d.update(drafts=d["drafts"][1:]), "(맨 위)"),
    # 팀원 리뷰(2026-11-16) 1.1.1 ③ — 다른 요구의 근거를 인용 · 어느 요구의 것인지 밝히지 않은 근거
    ("다른 요구의 근거 인용", lambda d: d["drafts"][0]["claims"][0]["evidence_ids"].append(
        next(e["evidence_id"] for e in d["evidence"] if e["requirement_id"] != d["drafts"][0]["requirement_id"])), "(맨 위)"),
    ("요구 없는 근거", lambda d: d["evidence"][0].update(requirement_id=None), "(맨 위)"),
])
def test_real_results_with_planted_defects_fail(converted, name, edit, where):
    problems = _bad(converted, edit)
    assert problems and any(where in p.loc for p in problems), (name, problems[:3])


# ── 팀원 리뷰(2026-11-16) 1.1.1 ① 재현 — H21 근거의 기간을 비운 채 「효력 있음」을 주면 세 겹을 모두 지났다
H21 = "HIST-A-2025/QTE-REQ-B-2025-0021/01"


def _h21_evidence(cs, **over):
    meta = next(m for m in cs.documents if m.doc.key == H21)
    ev = {"evidence_id": "EV-H21", "requirement_id": "R01",
          "source": {"doc": meta.doc.model_dump(), "path": meta.path, "sha256": meta.sha256,
                     "locator": {"kind": "lines", "start": 17, "end": 17}, "literal": "310원/개", "chunk_ids": [f"{H21}#L17"]}}
    ev.update(over)
    return meta, ev


def _layers(converted, ev):
    cs, data = converted[("D01", "collection")]
    data = copy.deepcopy(data)
    data["evidence"].append(ev)
    rep = check_data(data)
    if not rep.ok:
        return rep.problems, None, None
    return [], check_against_chunks(rep.model, cs), check_against_root(rep.model, ROOT)


def test_h21_blank_period_claiming_effect_is_caught_against_the_document(converted):
    cs, _ = converted[("D01", "collection")]
    meta, _ = _h21_evidence(cs)
    assert in_effect(cs.as_of, meta.effective_from, meta.effective_until) is False      # 10/1 00:00 만료 · 판단 10/13
    # 실제 기간 + 「효력 있음」은 모델 층에서 막힌다(그 전부터)
    _, ev = _h21_evidence(cs, effective_from=meta.effective_from.isoformat(), effective_until=meta.effective_until.isoformat(),
                          in_effect=True)
    model, _, _ = _layers(converted, ev)
    assert model and "효력" in str(model[0])
    # 기간을 비우고 「효력 있음」만 — 이제 모델 층이 바탕을 묻는다
    _, ev = _h21_evidence(cs, in_effect=True)
    model, _, _ = _layers(converted, ev)
    assert model and "바탕" in str(model[0])
    # 바탕을 「기간 제한 없음」이라 거짓으로 적으면 모델은 지나가지만 조각 묶음(문서 정보) · 원문(패킷) 대조가 잡는다
    _, ev = _h21_evidence(cs, effective_status="unbounded", in_effect=True)
    model, chunks, root = _layers(converted, ev)
    assert model == []
    assert {p.loc for p in chunks} >= {f"evidence[{len(converted[('D01', 'collection')][1]['evidence'])}].in_effect",
                                       f"evidence[{len(converted[('D01', 'collection')][1]['evidence'])}].effective_status"}
    assert any(p.loc.endswith(".in_effect") and "패킷" in p.msg for p in root)
    # 문서 정보를 옮겨 적은 정직한 판정은 세 겹을 모두 지난다
    _, ev = _h21_evidence(cs, effective_from=meta.effective_from.isoformat(), effective_until=meta.effective_until.isoformat(),
                          in_effect=False)
    assert _layers(converted, ev) == ([], [], [])


@pytest.mark.parametrize("case,stage", [("D01", "intake"), ("D01", "collection"), ("E16", "pre_submission")])
def test_real_chunk_sets_pass_the_rebuild_check(case, stage):
    """팀원 리뷰 1.1.1 ② — 실제 조각 묶음은 같은 판의 로더로 다시 지은 결과와 같다(오탐 0). 72개 전부는 검사 명령으로 잰다."""
    cs, _ = build_chunk_set(ROOT, case, stage)
    assert check_against_root(cs, ROOT) == []
