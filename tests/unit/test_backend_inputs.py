"""Development boundary checks against tiny, fully synthetic manifest trees."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from optidocu.backend.inputs import DatasetInputs, InputError


BASE = "datasets/automotive-rfq"
MANIFESTS = f"{BASE}/manifests"


def write_json(root, relative, value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"path": relative, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def build_tree(root, *, doc_overrides=None, packet_overrides=None, state_overrides=None, split="development"):
    document_path = f"{BASE}/histories/H01/rfq.md"
    document_bytes = b"# Synthetic business document\n"
    path = root / document_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(document_bytes)
    document = {
        "world_id": "HIST-A-2025", "doc_id": "H01-RFQ", "doc_revision": "1.0",
        "path": document_path, "sha256": hashlib.sha256(document_bytes).hexdigest(),
        "available_at": "2025-10-01T08:00:00+09:00",
        "effective_from": "2026-01-01T00:00:00+09:00", "effective_until": None,
        **(doc_overrides or {}),
    }
    identity = {"world_id": "SCN-D01", "request_id": "REQ-DEMO", "request_rev": "01", "stage": "intake", "as_of": "2025-10-01T09:00:00+09:00"}
    registry = write_json(root, f"{MANIFESTS}/document-registry.json", {"documents": []})
    allowlist = {
        "schema_version": "FORMS-LINK-1.1", "dataset_version": "SYNTHETIC-r1",
        **identity, "registry": registry, "documents": [document],
    }
    allowlist_ref = write_json(root, f"{MANIFESTS}/runtime-inputs/D01/intake.json", allowlist)
    packet = {
        "packet_id": "D01-intake", **identity, "source_allowlist": allowlist_ref,
        "documents": [document], **(packet_overrides or {}),
    }
    packet_ref = write_json(root, f"{MANIFESTS}/packets/D01/intake.json", packet)
    state = {
        "case_key": "D01", "split": split, **identity,
        "packet": packet_ref, "source_allowlist": allowlist_ref, "document_count": 1,
        **(state_overrides or {}),
    }
    write_json(root, f"{MANIFESTS}/stage-input-index.json", {"dataset_version": "SYNTHETIC-r1", "states": [state]})
    return document


class DatasetInputsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def assert_code(self, code, function, *args):
        with self.assertRaises(InputError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code)

    def test_indexed_historical_document_is_allowed_despite_other_world_and_future_effect(self):
        build_tree(self.root)
        inputs = DatasetInputs(self.root)
        snapshot = inputs.load("D01", "intake")
        self.assertEqual(snapshot.world_id, "SCN-D01")
        self.assertEqual(snapshot.documents[0]["world_id"], "HIST-A-2025")
        self.assertEqual(snapshot.to_dict()["documents"], list(snapshot.documents))
        self.assertEqual(snapshot, inputs.load("D01", "intake"))
        self.assertEqual(inputs.list_development_cases(), [{"case_key": "D01", "split": "development", "request_id": "REQ-DEMO", "stages": ["intake"]}])

    def test_snapshot_to_dict_does_not_expose_its_document_objects(self):
        build_tree(self.root)
        snapshot = DatasetInputs(self.root).load("D01", "intake")
        copied = snapshot.to_dict()
        copied["documents"][0]["doc_id"] = "changed"
        self.assertEqual(snapshot.documents[0]["doc_id"], "H01-RFQ")

    def test_evaluation_and_unindexed_case_are_rejected_before_reading(self):
        inputs = DatasetInputs(self.root)
        for case in ("E01", "D09", "D00", "../../E01"):
            with self.subTest(case=case):
                self.assert_code("development_only", inputs.load, case, "intake")

    def test_evaluation_split_is_rejected(self):
        build_tree(self.root, split="evaluation")
        inputs = DatasetInputs(self.root)
        self.assertEqual(inputs.list_development_cases(), [])
        self.assert_code("development_only", inputs.load, "D01", "intake")

    def test_future_available_time_is_rejected(self):
        build_tree(self.root, doc_overrides={"available_at": "2025-10-01T09:00:01+09:00"})
        self.assert_code("future_input", DatasetInputs(self.root).load, "D01", "intake")

    def test_naive_timestamp_is_rejected(self):
        build_tree(self.root, doc_overrides={"available_at": "2025-10-01T08:00:00"})
        self.assert_code("invalid_input_time", DatasetInputs(self.root).load, "D01", "intake")

    def test_changed_source_hash_is_rejected(self):
        document = build_tree(self.root)
        (self.root / document["path"]).write_bytes(b"changed source")
        self.assert_code("input_hash_mismatch", DatasetInputs(self.root).load, "D01", "intake")

    def test_changed_registry_hash_is_rejected(self):
        build_tree(self.root)
        (self.root / MANIFESTS / "document-registry.json").write_bytes(b"changed registry")
        self.assert_code("input_hash_mismatch", DatasetInputs(self.root).load, "D01", "intake")

    def test_changed_allowlist_and_packet_hash_are_rejected(self):
        for relative in ("runtime-inputs/D01/intake.json", "packets/D01/intake.json"):
            with self.subTest(path=relative):
                build_tree(self.root)
                path = self.root / MANIFESTS / relative
                path.write_bytes(path.read_bytes() + b" ")
                self.assert_code("input_hash_mismatch", DatasetInputs(self.root).load, "D01", "intake")

    def test_packet_cannot_add_documents_to_allowlist(self):
        build_tree(self.root, packet_overrides={"documents": []})
        self.assert_code("input_document_mismatch", DatasetInputs(self.root).load, "D01", "intake")

    def test_excluded_authoring_and_evaluation_paths_are_rejected(self):
        for path in (f"{BASE}/evaluation/answers.md", f"{BASE}/authoring/design.md", f"{BASE}/rfqs/authoring/explanation.md", f"{MANIFESTS}/document-registry.json"):
            with self.subTest(path=path):
                build_tree(self.root, doc_overrides={"path": path})
                self.assert_code("excluded_input", DatasetInputs(self.root).load, "D01", "intake")

    def test_path_traversal_is_rejected(self):
        build_tree(self.root, doc_overrides={"path": f"{BASE}/histories/../../outside.md"})
        self.assert_code("unsafe_input_path", DatasetInputs(self.root).load, "D01", "intake")

    def test_symlink_document_is_rejected(self):
        document = build_tree(self.root)
        path = self.root / document["path"]
        external = self.root / "outside.md"
        external.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(external)
        self.assert_code("unsafe_input_path", DatasetInputs(self.root).load, "D01", "intake")

    def test_index_cannot_redirect_packet_path(self):
        build_tree(self.root, state_overrides={"packet": {"path": "arbitrary.json", "sha256": "0" * 64}})
        self.assert_code("invalid_input_manifest", DatasetInputs(self.root).load, "D01", "intake")

    def test_packet_identity_must_match_index(self):
        build_tree(self.root, packet_overrides={"world_id": "SCN-D02"})
        self.assert_code("input_identity_mismatch", DatasetInputs(self.root).load, "D01", "intake")


if __name__ == "__main__":
    unittest.main()
