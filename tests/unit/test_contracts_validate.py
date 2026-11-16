"""형식 검사 명령(contracts/validate.py · __main__.py)과 JSON Schema 내보내기(schema.py)."""

import hashlib
import json
from pathlib import Path

import pytest

from optidocu.contracts import schema
from optidocu.contracts.__main__ import main
from optidocu.contracts.validate import check_data, check_file
from optidocu.ingestion.build import build_chunk_set, serialize

REQ_MD = """# 시험 요구 표

문서번호: TST-REQ-01 · 개정: 1.0
요청번호: REQ-T-0001 · 요청개정: 01
대상: PRG-T / T-100 A
열람 가능: 2025-10-01T08:10:00+09:00 · 상태: 발행

구매 목적은 예비품 보충이다.

| 요구번호 | 분야 | 요구 |
| --- | --- | --- |
| R01 | 수량 | 1,000개 1로트 |
| R02 | 포장 | 50개/상자 |
""".encode("utf-8")
DOC = "SCN-D99/TST-DOC-00/1.0"


@pytest.fixture
def case(packet_tree, tmp_path):
    """D99 접수 패킷(요구 표 문서 하나) · 그 조각 묶음 파일 · 그 위의 패킷 단위 결과 dict."""
    root = packet_tree([("rfqs/D99/requirements.md", REQ_MD, None)], case="D99", world="SCN-D99")
    cs, _ = build_chunk_set(root, "D99", "intake")
    chunks = tmp_path / "chunks"
    chunks.mkdir()
    (chunks / "D99-intake.json").write_bytes(serialize(cs))
    sha = hashlib.sha256(REQ_MD).hexdigest()

    def span(line, literal):
        return {"doc": {"world_id": "SCN-D99", "doc_id": "TST-DOC-00", "doc_revision": "1.0"},
                "path": "datasets/automotive-rfq/rfqs/D99/requirements.md", "sha256": sha,
                "locator": {"kind": "lines", "start": line, "end": line}, "literal": literal, "chunk_ids": [f"{DOC}#L{line}"]}

    result = {
        "contract_version": "0.2", "contract_type": "packet_result", "dataset_version": cs.dataset_version,
        "case_key": "D99", "split": "development", "packet_id": "D99-intake", "packet_sha256": cs.packet_sha256,
        "world_id": "SCN-D99", "request_id": "REQ-T-0001", "request_rev": "01", "stage": "intake",
        "as_of": "2025-10-01T09:00:00+09:00",
        "chunk_set_sha256": hashlib.sha256((chunks / "D99-intake.json").read_bytes()).hexdigest(),
        "requirements": [
            {"requirement_id": "R01", "id_form": "numbered", "request_id": "REQ-T-0001", "request_rev": "01",
             "category": "수량", "text": "1,000개 1로트", "source": span(12, "| R01 | 수량 | 1,000개 1로트 |")},
            {"requirement_id": "REQ-P8", "id_form": "paragraph_line", "request_id": "REQ-T-0001", "request_rev": "01",
             "text": "구매 목적은 예비품 보충이다.", "source": span(8, "구매 목적은 예비품 보충이다.")},
        ],
        "evidence": [{"evidence_id": "EV-1", "requirement_id": "R01", "source": span(12, "1,000개 1로트"),
                      "effective_status": "unbounded", "in_effect": True}],     # 문서에 효력 기간이 없다(패킷 null)
        "drafts": [{"requirement_id": "R01", "review_status": "확인", "text": "1,000개 1로트로 검토합니다.",
                    "claims": [{"claim_id": "C01", "judgment": "수량은 1,000개 1로트다.", "type": "직접사실",
                                "evidence_ids": ["EV-1"]}],
                    "generation": {"method": "fixed"}}],
        "checks": [{"requirement_id": "R01", "draft_status": "확인", "checker": {"method": "rule"},
                    "evidence_checks": [{"evidence_id": "EV-1", "in_packet": True, "literal_matches": True}]}],
    }
    return root, chunks, result


def write(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_chunk_set_and_packet_result_pass(case, tmp_path):
    root, chunks, result = case
    assert check_file(chunks / "D99-intake.json", root=root).ok
    rep = check_file(write(tmp_path, "r.json", result), chunks=chunks, root=root)
    assert rep.ok, rep.problems


def test_old_or_unknown_version_and_type_are_named(case):
    _, chunks, _ = case
    old = json.loads((chunks / "D99-intake.json").read_text(encoding="utf-8"))
    old["contract_version"] = "0.1"
    del old["contract_type"]
    locs = [p.loc for p in check_data(old).problems]
    assert locs == ["contract_version", "contract_type"]
    assert "판 바꾸기" in str(check_data(old).problems[0])
    assert check_data([1, 2]).problems[0].msg.startswith("맨 위가")


def test_problems_say_which_field_and_why(case):
    _, _, result = case
    bad = json.loads(json.dumps(result))
    bad["requirements"][0]["requirement_id"] = "R02"
    bad["drafts"][0]["claims"][0]["type"] = "추정"
    bad["evidence"][0]["source"]["locator"]["start"] = 0
    bad["checks"][0]["extra"] = 1
    probs = {p.loc: p.msg for p in check_data(bad).problems}
    assert "머리" in probs["requirements[0]"]
    assert "허용된 값이 아니다" in probs["drafts[0].claims[0].type"]
    assert "너무 작다" in probs["evidence[0].source.locator.start"]
    assert "모르는 칸" in probs["checks[0].extra"]


@pytest.mark.parametrize("edit,where", [
    (lambda r: r["requirements"][0]["source"].update(literal="| R01 | 수량 | 2,000개 1로트 |"), "literal"),
    (lambda r: r["requirements"][1].update(requirement_id="REQ-P12", source={**r["requirements"][1]["source"],
                                           "locator": {"kind": "lines", "start": 12, "end": 12}, "chunk_ids": [],
                                           "literal": "R01"}), "requirements[1]"),
    (lambda r: r["evidence"][0]["source"].update(sha256="0" * 64), "sha256"),
    (lambda r: r["evidence"][0]["source"].update(locator={"kind": "lines", "start": 40, "end": 40}, chunk_ids=[]), "locator"),
])
def test_root_check_catches_source_drift(case, tmp_path, edit, where):
    root, _, result = case
    edit(result)
    rep = check_file(write(tmp_path, "r.json", result), root=root)
    assert not rep.ok and any(where in p.loc for p in rep.problems), rep.problems


@pytest.mark.parametrize("edit,where", [
    (lambda r: r["evidence"][0]["source"].update(
        chunk_ids=[], doc={"world_id": "SCN-D99", "doc_id": "TST-DOC-09", "doc_revision": "1.0"}), "doc"),
    (lambda r: r["evidence"][0]["source"].update(chunk_ids=[f"{DOC}#L12", f"{DOC}#L11"],
                                                locator={"kind": "lines", "start": 11, "end": 12}), "chunk_ids"),
    (lambda r: r.update(packet_sha256="f" * 64), "packet_sha256"),
    (lambda r: r.update(chunk_set_sha256="e" * 64), "chunk_set_sha256"),
    (lambda r: r["evidence"][0].update(target="PRG-X"), "target"),
])
def test_chunk_check_catches_documents_outside_the_packet(case, tmp_path, edit, where):
    _, chunks, result = case
    edit(result)
    rep = check_file(write(tmp_path, "r.json", result), chunks=chunks)
    assert not rep.ok and any(where in p.loc for p in rep.problems), rep.problems


def test_cli_exit_codes(case, tmp_path, capsys):
    root, chunks, result = case
    good = write(tmp_path, "good.json", result)
    assert main(["validate", str(good), str(chunks / "D99-intake.json"), "--chunks", str(chunks), "--root", str(root)]) == 0
    out = capsys.readouterr().out
    assert "✓" in out and "packet_result D99-intake · 요구 2 · 근거 1 · 초안 1 · 점검 1" in out
    assert out.splitlines()[-1] == "합계: 파일 2 · 통과 2 · 실패 0"
    bad = write(tmp_path, "bad.json", {**result, "stage": "later"})
    assert main(["validate", str(good), str(bad)]) == 1
    out = capsys.readouterr().out
    assert "✘" in out and "stage:" in out and out.splitlines()[-1] == "합계: 파일 2 · 통과 1 · 실패 1"
    assert main(["validate", str(write(tmp_path, "x.json", "{not json"))]) == 2
    assert main(["validate", str(tmp_path / "none.json")]) == 2
    assert main(["validate", str(good), "--chunks", str(tmp_path / "missing")]) == 2
    assert main(["validate"]) == 2
    assert main([]) == 2


def test_schema_files_are_current_and_check_detects_drift(tmp_path, capsys):
    assert schema.differing() == [], "python -m optidocu.contracts schema 로 다시 지어라"
    assert main(["schema", "--check"]) == 0
    out = tmp_path / "schema"
    assert main(["schema", "--out", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["chunk_set.schema.json", "packet_result.schema.json"]
    (out / "chunk_set.schema.json").write_text("{}\n", encoding="utf-8")
    assert main(["schema", "--check", "--out", str(out)]) == 1


def test_schema_shape():
    s = json.loads(schema.render("packet_result"))
    assert s["$id"] == "urn:optidocu:contracts:0.2:packet_result"
    assert s["properties"]["contract_type"]["const"] == "packet_result"
    assert s["properties"]["contract_version"]["const"] == "0.2"
    assert "Requirement" in s["$defs"] and "CheckResult" in s["$defs"]
    assert json.loads(Path(schema.SCHEMA_DIR / "packet_result.schema.json").read_bytes()) == s


# ── 팀원 리뷰(2026-11-16) 1.1.1 ① — 효력 판정은 문서 정보(--chunks) · 저장소의 패킷(--root)과 다시 잰다
def test_chunk_check_recomputes_effect_from_the_document_meta(case, tmp_path):
    _, chunks, result = case
    data = json.loads((chunks / "D99-intake.json").read_text(encoding="utf-8"))
    data["documents"][0]["effective_status"] = "unknown"           # 문서 정보가 「미상」이라 적었다(1.1.3 이후 로더의 꼴)
    for c in data["chunks"]:
        c["effective_status"] = "unknown"
    (chunks / "D99-intake.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    result["chunk_set_sha256"] = None
    rep = check_file(write(tmp_path, "r.json", result), chunks=chunks)
    locs = {p.loc for p in rep.problems}
    assert {"evidence[0].in_effect", "evidence[0].effective_status"} <= locs, rep.problems


@pytest.mark.parametrize("edit,where", [
    (lambda r: r.update(packet_sha256="f" * 64), "packet_sha256"),
    (lambda r: r["evidence"][0]["source"].update(
        chunk_ids=[], doc={"world_id": "SCN-D99", "doc_id": "TST-DOC-09", "doc_revision": "1.0"}), "evidence[0].source.doc"),
    (lambda r: r["evidence"][0].update(effective_status="unknown", in_effect=False), "evidence[0].in_effect"),
    (lambda r: r.update(case_key="D98", packet_id="D98-intake", world_id="SCN-D98"), "packet_id"),
])
def test_root_check_compares_with_the_repository_packet(case, tmp_path, edit, where):
    root, _, result = case
    edit(result)
    rep = check_file(write(tmp_path, "r.json", result), root=root)
    assert not rep.ok and any(p.loc.startswith(where) for p in rep.problems), rep.problems


# ── 팀원 리뷰(2026-11-16) 1.1.1 ② — 조각 묶음 --root 는 위치가 원문 범위 안인지 재고, 같은 판의 로더로 다시 지어 견준다
def _cs_data(chunks):
    return json.loads((chunks / "D99-intake.json").read_text(encoding="utf-8"))


def _row(data):
    return next(c for c in data["chunks"] if c["kind"] == "table_row")


def _l9999(data):
    """리뷰 재현 — 문서 파일 · 지문은 그대로 두고 조각 문구를 바꾼 뒤 위치 · ID 를 L9999 로 맞춘다(그 전에는 지났다)."""
    row = _row(data)
    row["text"] = "요구번호: R01 · 분야: 수량 · 요구: 9,999개 1로트"
    row["locator"] = {"kind": "lines", "start": 9999, "end": 9999}
    row["chunk_id"] = f"{DOC}#L9999"


def _move_to_blank(data):
    row = _row(data)
    row["locator"] = {"kind": "lines", "start": 9, "end": 9}           # L9 는 빈 줄(원문 범위 안 · 조각 없음)
    row["chunk_id"] = f"{DOC}#L9"


@pytest.mark.parametrize("edit,where", [
    (_l9999, "chunks[1].locator"),
    (lambda d: _row(d).update(text="요구번호: R01 · 분야: 수량 · 요구: 9,999개 1로트"), "chunks[1].text"),
    (lambda d: _row(d).update(section=["바꾼 절"]), "chunks[1].section"),
    (lambda d: _row(d).update(table_header=["a", "b", "c"]), "chunks[1].table_header"),
    (_move_to_blank, "chunks[1]"),
    (lambda d: d["chunks"].pop(), "chunks"),
    (lambda d: d["chunks"][0].update(locator={"kind": "lines", "start": 3, "end": 3}, chunk_id=f"{DOC}#L3"), "chunks[0].locator"),
    (lambda d: d["documents"][0].update(header_end_line=7), "documents[0].header_end_line"),
    (lambda d: d.update(max_chars=5), "diagnostics"),       # 적은 상한으로 다시 지으면 넘친 조각 진단이 생긴다
])
def test_root_check_rebuilds_the_chunk_set(case, tmp_path, edit, where):
    root, chunks, _ = case
    data = _cs_data(chunks)
    edit(data)
    rep = check_file(write(tmp_path, "cs.json", data), root=root)
    assert not rep.ok and any(p.loc.startswith(where) for p in rep.problems), rep.problems


def test_root_check_reports_text_as_search_text(case, tmp_path):
    root, chunks, _ = case
    data = _cs_data(chunks)
    _row(data)["text"] = "| R01 | 수량 | 1,000개 1로트 |"                   # 원문 줄 그대로 — 검색용 글(머리행 덧붙임)이 아니다
    rep = check_file(write(tmp_path, "cs.json", data), root=root)
    msg = next(p.msg for p in rep.problems if p.loc == "chunks[1].text")
    assert "검색용 글" in msg and "변환" in msg


def test_root_check_uses_the_recorded_limit(packet_tree, tmp_path):
    root = packet_tree([("rfqs/T01/long.md", "long-paragraph.md", None)])
    cs, _ = build_chunk_set(root, "T01", "intake", max_chars=300)
    path = tmp_path / "T01-intake.json"
    path.write_bytes(serialize(cs))
    assert json.loads(path.read_text(encoding="utf-8"))["max_chars"] == 300
    assert check_file(path, root=root).ok


def test_empty_chunk_ids_mean_a_position_without_chunks(case, tmp_path):
    """근거의 chunk_ids=[] 는 「조각이 없는 자리」(머리말 · 표 머리행 · 빈 행 · SVG)라는 뜻 — 조각이 있는 자리면 틀린 곳이다."""
    _, chunks, result = case
    result["evidence"][0]["source"]["chunk_ids"] = []
    rep = check_file(write(tmp_path, "r.json", result), chunks=chunks)
    assert [p.loc for p in rep.problems] == ["evidence[0].source.chunk_ids"] and "비웠다" in rep.problems[0].msg
    header = {**result["evidence"][0]["source"], "locator": {"kind": "lines", "start": 3, "end": 3},
              "literal": "TST-REQ-01", "chunk_ids": []}
    result["evidence"][0]["source"] = header                               # 머리말 줄 — 조각이 없어 비우는 것이 맞다
    assert check_file(write(tmp_path, "r.json", result), chunks=chunks).ok
    wide = {**header, "locator": {"kind": "lines", "start": 12, "end": 13}, "literal": "R02", "chunk_ids": [f"{DOC}#L12"]}
    result["evidence"][0]["source"] = wide
    rep = check_file(write(tmp_path, "r.json", result), chunks=chunks)
    assert any("빠뜨렸다" in p.msg for p in rep.problems), rep.problems


def test_default_limit_is_the_splitter_limit():
    from optidocu.contracts.documents import DEFAULT_MAX_CHARS
    from optidocu.ingestion.splitter import MAX_CHARS

    assert DEFAULT_MAX_CHARS == MAX_CHARS == 800


# ── 팀원 리뷰(2026-11-16) 1.1.1 ④ — 이상한 JSON 은 TypeError 대신 칸의 자리와 까닭으로
WEIRD = [[1], {"a": 1}, 1, 1.5, True, None, "", [], {}]


@pytest.mark.parametrize("value", WEIRD)
def test_odd_contract_type_and_version_are_located(case, value):
    """리뷰 재현 — contract_type 에 목록을 넣으면 TypeError(unhashable type)가 났다."""
    _, _, result = case
    rep = check_data({**result, "contract_type": value})
    assert [p.loc for p in rep.problems] == ["contract_type"] and rep.model is None
    rep = check_data({**result, "contract_version": value})
    assert [p.loc for p in rep.problems] == ["contract_version"]


@pytest.mark.parametrize("where", ["requirements", "evidence", "drafts", "checks", "split", "as_of"])
@pytest.mark.parametrize("value", WEIRD)
def test_odd_field_values_never_raise(case, where, value):
    _, _, result = case
    rep = check_data({**result, where: value})
    assert all(p.loc and p.msg for p in rep.problems)
    if value not in ([], {}) or where in ("split", "as_of"):
        assert any(p.loc.startswith(where) or p.loc == "(맨 위)" for p in rep.problems), rep.problems


def test_odd_nested_values_are_located(case):
    _, _, result = case
    bad = json.loads(json.dumps(result))
    bad["evidence"][0]["source"]["chunk_ids"] = "SCN-D99/TST-DOC-00/1.0#L12"
    bad["requirements"][0]["source"] = [1]
    bad["drafts"][0]["claims"][0]["evidence_ids"] = [1]
    locs = {p.loc for p in check_data(bad).problems}
    assert {"evidence[0].source.chunk_ids", "requirements[0].source", "drafts[0].claims[0].evidence_ids[0]"} <= locs


def test_too_deep_json_and_top_level_shapes(tmp_path):
    deep = write(tmp_path, "deep.json", "[" * 100000 + "]" * 100000)
    rep = check_file(deep)
    assert rep.unreadable and "깊게" in rep.problems[0].msg
    assert main(["validate", str(deep)]) == 2
    assert [str(p) for p in check_data([1]).problems] == ["(맨 위): 맨 위가 JSON 객체가 아니다 — list"]


def test_root_check_does_not_leave_the_repository(case, tmp_path):
    root, _, result = case
    result["evidence"][0]["source"]["path"] = "datasets/automotive-rfq/../../../../etc/passwd"
    rep = check_file(write(tmp_path, "r.json", result), root=root)
    assert any(p.loc == "evidence[0].source.path" and "저장소 밖" in p.msg for p in rep.problems), rep.problems
