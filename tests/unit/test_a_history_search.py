from pathlib import Path

import pytest

from optidocu.a_pipeline.history import HistoryIndex, HistoryRecord, load_dataset_history
from optidocu.a_pipeline.history_sources import load_company_files
from optidocu.a_pipeline.retrieval import fusion


class Encoder:
    signature = "fixture-v1"

    def __init__(self):
        self.calls = []

    def encode(self, texts, *, query=False):
        self.calls.append((query, texts))
        return [[1.0, 0.0] if "inspection" in text else [0.0, 1.0] for text in texts]


def record(doc, *, kind="historical_reply", case="case-1", **overrides):
    return {
        "kind": kind, "case_id": case, "doc_id": doc, "revision": "B",
        "source": f"{doc}.md", "locator": "L3", "text": f"inspection {doc}",
        "available_at": "2026-01-01T10:00:00+09:00", **overrides,
    }


def test_index_reuses_vectors_updates_complete_document_and_filters(tmp_path):
    pytest.importorskip("numpy")
    encoder = Encoder()
    index = HistoryIndex(tmp_path / "cases.sqlite", embedder=encoder)
    docs = [record("alpha"), record("beta"), record("prior", case="other"),
            record("routed", case="third", kind="assignment"),
            record("future", case="later", available_at="2026-01-04T14:00:00+09:00"),
            record("new", kind="company_document", effective_from="2026-02-01T00:00:00Z"),
            record("expired", kind="company_document", effective_until="2026-01-02T00:00:00Z"),
            record("valid", kind="company_document", case="")]
    assert index.register("A", "X", docs)["embedded"] == len(docs)
    assert index.register("A", "X", docs)["embedded"] == 0
    index.register("B", "X", [record("other-company")])
    index.register("A", "Y", [record("other-division")])
    args = ("A", "X", "inspection")
    as_of = "2026-01-02T09:00:00+09:00"
    routing = index.search(*args, purpose="routing", as_of=as_of, limit=10)
    evidence = index.search(*args, purpose="evidence", as_of=as_of, limit=10)
    assert {r["case_id"] for r in routing} == {"case-1", "other", "third"}
    assert len(routing) == 3
    assert {r["doc_id"] for r in evidence} == {"alpha", "beta", "prior", "valid"}
    old = next(r for r in evidence if r["doc_id"] == "alpha")
    updated = record("alpha", text="changed source", locator="L5")
    assert index.register("A", "X", [updated])["embedded"] == 1
    assert old["evidence_id"] not in {r["evidence_id"] for r in index.search(
        *args, purpose="evidence", as_of=as_of, limit=10)}


def test_one_import_does_not_partially_replace_existing_document(tmp_path):
    pytest.importorskip("numpy")
    index = HistoryIndex(tmp_path / "cases.sqlite", embedder=Encoder())
    index.register("A", "X", [record("original")])
    with pytest.raises(ValueError):
        index.register("A", "X", [record("original", text="replaced"), record("invalid", case="")])
    hit, = index.search("A", "X", "inspection", purpose="routing", as_of="2026-01-05T00:00:00Z")
    assert hit["text"] == "inspection original"


def test_company_files_create_physical_citations_without_routing_labels(tmp_path):
    text = "# 생산 전 준비\n\n측정기 교정 이력을 확인해 주세요.\n"
    (tmp_path / "작업 표준.md").write_text(text, encoding="utf-8")
    metadata = {"source": "작업 표준.md", "doc_id": "작업 표준 007", "kind": "company_document",
                "revision": "A-4", "available_at": "2026-01-29T00:00:00Z"}
    item, = load_company_files(tmp_path, [metadata])
    assert item.source == "작업 표준.md" and item.locator == "L3"
    assert item.text == "측정기 교정 이력을 확인해 주세요."
    assert item.department == ""
    with pytest.raises(ValueError):
        load_company_files(tmp_path, [{**metadata, "source": "../README.md"}])


def test_fixture_import_never_promotes_scenario_material_and_packet_is_stricter():
    root = Path(__file__).resolve().parents[2]
    supplied = load_dataset_history(root)
    packet = load_dataset_history(root / "datasets/automotive-rfq", "D01")
    assert {r.case_id for r in supplied if r.kind == "assignment"} == {f"H{i:02}" for i in range(1, 25)}
    assert {r.evidence_id for r in packet} < {r.evidence_id for r in supplied}
    assert all("/histories/H" in r.source or "/company-a/" in r.source for r in supplied)


def test_exact_identifier_lexical_leg_and_timezone_validation():
    assert fusion("GS-112", ["GS-113", "GS-112"], [0.99, 0.98])[0] == 1
    with pytest.raises(ValueError):
        HistoryRecord.model_validate(record("secret", available_at="2026-01-01"))


def test_pruned_mount_uses_pinned_metadata_and_reads_business_bytes_only_from_mount(tmp_path):
    import json
    import shutil
    from optidocu.backend.inputs import InputError

    checkout = Path(__file__).resolve().parents[2]
    selected = json.loads((checkout / "configs/a-pipeline/company-history.json").read_text(encoding="utf-8"))
    (tmp_path / "manifests").mkdir()
    (tmp_path / "manifests/stage-input-index.json").touch()
    for names in selected["sources"].values():
        for name in names:
            destination = tmp_path / Path(name).relative_to("datasets/automotive-rfq")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(checkout / name, destination)
    assert len(load_dataset_history(tmp_path)) == len(load_dataset_history(checkout))
    destination.write_text("changed business bytes")
    with pytest.raises(InputError, match="fixed hash"):
        load_dataset_history(tmp_path)
    destination.unlink()
    with pytest.raises(ValueError, match="Cannot read registered company source"):
        load_dataset_history(tmp_path)


def test_applicability_comes_from_declared_scope_and_never_from_document_identity(tmp_path):
    (tmp_path / "DWG-99-policy.md").write_text("# 검토 기준\n\n보관 시료 5개.\n", encoding="utf-8")
    meta = {"source": "DWG-99-policy.md", "doc_id": "DWG-99", "kind": "company_document",
            "revision": "A", "available_at": "2026-01-01T00:00:00Z"}
    unspecified, = load_company_files(tmp_path, [meta])
    assert unspecified.scope_kind == "unspecified" and not unspecified.target
    targeted, = load_company_files(tmp_path, [{**meta, "target": "DWG-99/F"}])
    assert (targeted.scope_kind, targeted.target) == ("specific", "DWG-99/F")
    global_policy, = load_company_files(tmp_path, [{**meta, "scope_kind": "company_wide"}])
    assert global_policy.scope_kind == "company_wide"
    with pytest.raises(ValueError, match="explicit target"):
        load_company_files(tmp_path, [{**meta, "scope_kind": "specific"}])
    with pytest.raises(ValueError, match="narrower target"):
        load_company_files(tmp_path, [{**meta, "target": "DWG-99/F", "scope_kind": "company_wide"}])


def test_snapshot_drawing_evidence_carries_exact_target_on_every_chunk():
    repo = Path(__file__).resolve().parents[2]
    records = load_dataset_history(repo)
    procedure = [r for r in records if r.doc_id == "RT-B210-RP0-IP"]
    assert procedure and all((r.scope_kind, r.target) == ("specific", "DWG-B-EM210/P0") for r in procedure)
    company_wide = {r.doc_id for r in records if r.scope_kind == "company_wide"}
    assert company_wide == {"A-OPS-001-W"}


def test_ranked_general_policy_can_complement_case_and_specific_standards(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    index = HistoryIndex(tmp_path / "search.sqlite", embedder=Encoder())
    docs = [record("HISTORY"), *[record(f"STANDARD-{i}", kind="company_document",
            scope_kind="specific", target=f"DWG-{i}", text=f"SCOPED {i} inspection") for i in range(3)],
            record("GENERAL", kind="company_document", scope_kind="company_wide",
                   text="Company policy for inspection release")]
    index.register("A", "X", docs)
    def fixture_ranking(query, passages, similarities, codes=()):
        order = {"inspection HISTORY": 0, "DWG-0": 1, "DWG-1": 2, "DWG-2": 3, "Company policy": 4}
        return sorted(range(len(passages)), key=lambda i: next(rank for text, rank in order.items() if text in passages[i]))
    monkeypatch.setattr("optidocu.a_pipeline.history.fusion", fixture_ranking)
    criteria = {"purpose": "evidence", "as_of": "2026-07-01T08:00:00Z", "limit": 3}
    hits = index.search("A", "X", "DWG-0 inspection", **criteria)
    assert [r["doc_id"] for r in hits] == ["HISTORY", "STANDARD-0", "GENERAL"]
    unrelated = index.search("A", "X", "DWG-0 drilling", **criteria)
    assert [r["doc_id"] for r in unrelated] == ["HISTORY", "STANDARD-0", "STANDARD-1"]
    # The model's question can omit the RFQ identifier. Keep the exact match in either input.
    for question, codes in [("inspection", ["dwg-1"]), ("DWG-1 inspection", [])]:
        hits = index.search("A", "X", question, codes=codes, **criteria)
        assert [r["doc_id"] for r in hits] == ["HISTORY", "GENERAL", "STANDARD-1"]
    for question, codes in [("DWG-10 inspection", []), ("inspection", ["dwg-1/a"])]:
        hits = index.search("A", "X", question, codes=codes, **criteria)
        assert [r["doc_id"] for r in hits] == ["HISTORY", "STANDARD-0", "GENERAL"]
    hits = index.search("A", "X", "inspection", codes=["dwg-0", "dwg-1"], **criteria)
    assert [r["doc_id"] for r in hits] == ["HISTORY", "STANDARD-0", "STANDARD-1"]


def test_routing_rules_require_current_registered_company_scope(tmp_path):
    index = HistoryIndex(tmp_path / "rules.sqlite", embedder=Encoder())
    fields = dict(kind="company_document", case="", scope_kind="company_wide",
                  text="요구 또는 변경: 검사 · 주검토: Q")
    index.register("A", "X", [record("valid", **fields), record("later", **fields, effective_from="2027-01-01T00:00:00Z")])
    as_of = "2026-03-01T00:00:00Z"
    assert [rule["doc_id"] for rule in index.routing_rules("A", "X", as_of)] == ["valid"]
    assert index.routing_rules("A", "Y", as_of) == []


def test_named_reference_requires_customer_revision_validity_and_target(tmp_path):
    pytest.importorskip("numpy")
    index = HistoryIndex(tmp_path / "refs.sqlite", embedder=Encoder())
    def standard(doc, **kwargs):
        return record(doc, kind="company_document", case="", **kwargs)

    index.register("A", "X", [
        standard("SPEC", revision="1.0"), standard("SPEC", revision="1.01"),
        standard("OLD", effective_until="2026-01-02T00:00:00+09:00"),
        standard("OTHER", scope_kind="specific", target="P-2"), standard("NO-RFQ"),
    ])
    hits = index.search("A", "X", "NO-RFQ/B SPEC/1.0", purpose="evidence",
                        as_of="2026-01-03T00:00:00+09:00", codes=["P-1"],
                        rfq_excerpts=("SPEC/1.0, OLD/B, OTHER/B",))
    assert [(h["doc_id"], h["revision"]) for h in hits if h.get("rfq_named_reference")] == [("SPEC", "1.0")]
    assert hits[0]["doc_id"] == "SPEC"
