"""Storage tests use temporary synthetic bytes, never business or evaluation data."""

import hashlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from optidocu.backend.storage import BlobStore, StorageError


class BlobStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.store = BlobStore(self.root / "storage")

    def assert_code(self, code, function, *args):
        with self.assertRaises(StorageError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code)

    def test_content_address_and_duplicate(self):
        content = b"document bytes"
        first = self.store.put_bytes(content)
        second = self.store.put_bytes(content)
        self.assertEqual(first, second)
        self.assertEqual(first.sha256, hashlib.sha256(content).hexdigest())
        self.assertEqual(first.size, len(content))
        self.assertEqual(self.store.read(first.relative_path, first.sha256), content)
        self.assertEqual(len(list(self.store.root.rglob(first.sha256))), 1)

    def test_concurrent_deduplication_publishes_complete_bytes(self):
        content = b"parallel content" * 8192
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(self.store.put_bytes, [content] * 16))
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(self.store.read(results[0].relative_path), content)
        self.assertFalse(list(self.store.root.rglob(".pending-*")))

    def test_corrupt_existing_blob_is_not_trusted_or_overwritten(self):
        blob = self.store.put_bytes(b"original")
        (self.store.root / blob.relative_path).write_bytes(b"corrupt")
        self.assert_code("blob_integrity_error", self.store.put_bytes, b"original")
        self.assertEqual((self.store.root / blob.relative_path).read_bytes(), b"corrupt")

    def test_named_artifact_is_immutable_and_canonical(self):
        first = self.store.save_json("runs/one/result.json", {"b": 2, "a": 1})
        second = self.store.save_json("runs/one/result.json", {"a": 1, "b": 2})
        self.assertEqual(first, second)
        self.assertEqual(json.loads(self.store.read(first.relative_path)), {"a": 1, "b": 2})
        self.assert_code("blob_integrity_error", self.store.save_json, first.relative_path, {"a": 3})

    def test_named_bytes_preserve_exact_serialization_and_reject_conflicts(self):
        content = b'{"value": 1}\n'
        first = self.store.save_bytes("runs/one/packet.json", content)
        self.assertEqual(first.sha256, hashlib.sha256(content).hexdigest())
        self.assertEqual(self.store.read(first.relative_path, first.sha256), content)
        self.assertEqual(first, self.store.save_bytes(first.relative_path, content))
        self.assert_code("blob_integrity_error", self.store.save_bytes, first.relative_path, content.rstrip())
        self.assertEqual(self.store.read(first.relative_path), content)
        with self.assertRaises(TypeError):
            self.store.save_bytes("runs/one/string.json", "not bytes")

    def test_traversal_and_absolute_paths_are_rejected(self):
        for path in ("../outside", "/absolute", "runs/../outside", "runs//file", "runs/./file", "x\\y", ""):
            with self.subTest(path=path):
                self.assert_code("unsafe_storage_path", self.store.read, path)
                self.assert_code("unsafe_storage_path", self.store.save_json, path, {})

    def test_symlinked_file_and_parent_are_rejected(self):
        outside = self.root / "outside"
        outside.write_bytes(b"outside")
        (self.store.root / "file-link").symlink_to(outside)
        (self.store.root / "directory-link").symlink_to(self.root, target_is_directory=True)
        self.assert_code("unsafe_storage_path", self.store.read, "file-link")
        self.assert_code("unsafe_storage_path", self.store.read, "directory-link/outside")
        self.assert_code("unsafe_storage_path", self.store.save_json, "directory-link/new", {})

    def test_symlinked_root_and_ancestor_are_rejected(self):
        link = self.root / "root-link"
        link.symlink_to(self.store.root, target_is_directory=True)
        self.assert_code("unsafe_storage_path", BlobStore, link)
        self.assert_code("unsafe_storage_path", BlobStore, link / "child")

    def test_missing_file_has_stable_error(self):
        self.assert_code("blob_not_found", self.store.read, "missing")


if __name__ == "__main__":
    unittest.main()
