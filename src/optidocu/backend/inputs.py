"""Validate the development packet boundary before invoking the existing core."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any


BASE = "datasets/automotive-rfq"
MANIFESTS = f"{BASE}/manifests"
STAGES = ("intake", "collection", "pre_submission")
IDENTITY_FIELDS = ("world_id", "request_id", "request_rev", "stage", "as_of")


class InputError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class FrozenInput:
    dataset_version: str
    case_key: str
    split: str
    world_id: str
    request_id: str
    request_rev: str
    stage: str
    as_of: str
    packet_id: str
    packet_path: str
    allowlist_path: str
    packet_sha256: str
    allowlist_sha256: str
    registry_sha256: str
    index_sha256: str
    documents: tuple[dict[str, Any], ...]
    input_sha256: str

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["documents"] = list(result["documents"])
        return result


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise InputError("invalid_input_time", "Input timestamps must be strings.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise InputError("invalid_input_time", "Input timestamp is not valid ISO 8601.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InputError("invalid_input_time", "Input timestamps require a timezone.")
    return parsed


class DatasetInputs:
    """Read only explicitly indexed D01-D08 packets, never evaluation answers."""

    def __init__(self, root: str | Path):
        self.root = Path(root).absolute()
        self._check_components(self.root)
        if not self.root.is_dir():
            raise InputError("dataset_not_found", "Dataset root was not found.")

    @staticmethod
    def _check_components(path: Path) -> None:
        for component in (*reversed(path.parents), path):
            if component.is_symlink():
                raise InputError("unsafe_input_path", "Input paths cannot contain symbolic links.")

    def _path(self, relative_path: Any, *, business_document: bool = False) -> Path:
        if not isinstance(relative_path, str) or not relative_path:
            raise InputError("unsafe_input_path", "Input path is missing.")
        parts = relative_path.split("/")
        if (
            PurePosixPath(relative_path).is_absolute()
            or "\\" in relative_path
            or any(part in ("", ".", "..") for part in parts)
            or any(ord(char) < 32 for char in relative_path)
            or not relative_path.startswith(BASE + "/")
        ):
            raise InputError("unsafe_input_path", "Input path is outside the dataset boundary.")
        if business_document:
            if (
                len(parts) < 4
                or parts[2] not in {"company-a", "histories", "rfqs", "support"}
                or any(part.lower() in {"authoring", "evaluation", "reviews", "manifests"} for part in parts)
                or parts[-1].lower() in {"readme.md", "basis-and-sources.md"}
            ):
                raise InputError("excluded_input", "The file is not an allowed business input.")
        target = self.root.joinpath(*parts)
        self._check_components(target)
        return target

    def _read(self, relative_path: Any, *, business_document: bool = False) -> bytes:
        target = self._path(relative_path, business_document=business_document)
        try:
            descriptor = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(descriptor, "rb") as stream:
                return stream.read()
        except FileNotFoundError as exc:
            raise InputError("input_not_found", "An indexed input file was not found.") from exc
        except OSError as exc:
            raise InputError("input_read_error", "An indexed input file could not be read.") from exc

    @staticmethod
    def _json(data: bytes) -> dict[str, Any]:
        try:
            parsed = json.loads(data)
        except (ValueError, UnicodeDecodeError) as exc:
            raise InputError("invalid_input_manifest", "Input manifest is not valid JSON.") from exc
        if not isinstance(parsed, dict):
            raise InputError("invalid_input_manifest", "Input manifest must be an object.")
        return parsed

    @staticmethod
    def _verify(data: bytes, reference: Any) -> str:
        if not isinstance(reference, dict) or not isinstance(reference.get("sha256"), str):
            raise InputError("invalid_input_manifest", "Input reference requires a hash.")
        expected = reference["sha256"]
        if not re.fullmatch(r"[0-9a-f]{64}", expected) or _hash(data) != expected:
            raise InputError("input_hash_mismatch", "An input file does not match its fixed hash.")
        if "bytes" in reference and reference["bytes"] != len(data):
            raise InputError("input_size_mismatch", "An input file does not match its fixed size.")
        return expected

    def _index(self) -> tuple[dict[str, Any], str]:
        data = self._read(f"{MANIFESTS}/stage-input-index.json")
        index = self._json(data)
        if not isinstance(index.get("dataset_version"), str) or not isinstance(index.get("states"), list):
            raise InputError("invalid_input_manifest", "Input index is missing its version or states.")
        return index, _hash(data)

    def list_development_cases(self) -> list[dict[str, Any]]:
        index, _ = self._index()
        cases: dict[str, dict[str, Any]] = {}
        for state in index["states"]:
            if not isinstance(state, dict):
                raise InputError("invalid_input_manifest", "Input index states must be objects.")
            key = state.get("case_key")
            if not isinstance(key, str) or not re.fullmatch(r"D0[1-8]", key) or state.get("split") != "development":
                continue
            if state.get("stage") not in STAGES:
                raise InputError("invalid_input_manifest", "Development packet has an unknown stage.")
            item = cases.setdefault(key, {"case_key": key, "split": "development", "request_id": state.get("request_id"), "stages": []})
            if state["stage"] in item["stages"]:
                raise InputError("invalid_input_manifest", "Development packet is indexed more than once.")
            item["stages"].append(state["stage"])
        for item in cases.values():
            item["stages"].sort(key=STAGES.index)
        return [cases[key] for key in sorted(cases)]

    def load(self, case_key: str, stage: str) -> FrozenInput:
        if not isinstance(case_key, str) or not re.fullmatch(r"D0[1-8]", case_key):
            raise InputError("development_only", "Only development cases D01-D08 can be run.")
        if stage not in STAGES:
            raise InputError("invalid_stage", "Unknown judgment stage.")
        index, index_hash = self._index()
        matches = [s for s in index["states"] if isinstance(s, dict) and s.get("case_key") == case_key and s.get("stage") == stage]
        if len(matches) != 1:
            raise InputError("packet_not_found", "The development packet is missing or ambiguous.")
        state = matches[0]
        if state.get("split") != "development":
            raise InputError("development_only", "Evaluation packets cannot be run by this service.")
        packet_path = f"{MANIFESTS}/packets/{case_key}/{stage}.json"
        allowlist_path = f"{MANIFESTS}/runtime-inputs/{case_key}/{stage}.json"
        references = (state.get("packet"), state.get("source_allowlist"))
        if any(not isinstance(ref, dict) for ref in references) or references[0].get("path") != packet_path or references[1].get("path") != allowlist_path:
            raise InputError("invalid_input_manifest", "Index references do not match the selected packet.")
        packet_bytes, allowlist_bytes = self._read(packet_path), self._read(allowlist_path)
        packet_hash = self._verify(packet_bytes, references[0])
        allowlist_hash = self._verify(allowlist_bytes, references[1])
        packet, allowlist = self._json(packet_bytes), self._json(allowlist_bytes)
        if packet.get("source_allowlist") != references[1]:
            raise InputError("input_identity_mismatch", "Packet and index refer to different allowlists.")
        if allowlist.get("dataset_version") != index["dataset_version"] or allowlist.get("schema_version") != "FORMS-LINK-1.1":
            raise InputError("input_identity_mismatch", "Dataset or input schema version does not match.")
        for field in IDENTITY_FIELDS:
            if not isinstance(state.get(field), str) or packet.get(field) != state[field] or allowlist.get(field) != state[field]:
                raise InputError("input_identity_mismatch", "Packet identity does not match the index.")
        if state["world_id"] != f"SCN-{case_key}" or packet.get("packet_id") != f"{case_key}-{stage}":
            raise InputError("input_identity_mismatch", "Packet case identity is inconsistent.")
        as_of = _time(state["as_of"])
        registry_ref = allowlist.get("registry")
        if not isinstance(registry_ref, dict) or registry_ref.get("path") != f"{MANIFESTS}/document-registry.json":
            raise InputError("invalid_input_manifest", "Registry reference is invalid.")
        registry_hash = self._verify(self._read(registry_ref["path"]), registry_ref)
        documents = allowlist.get("documents")
        if not isinstance(documents, list) or not documents or packet.get("documents") != documents or state.get("document_count") != len(documents):
            raise InputError("input_document_mismatch", "Packet document list does not match the allowlist and index.")
        keys: set[tuple[str, str, str]] = set()
        paths: set[str] = set()
        for document in documents:
            if not isinstance(document, dict):
                raise InputError("invalid_input_manifest", "Document references must be objects.")
            identity = tuple(document.get(field) for field in ("world_id", "doc_id", "doc_revision"))
            if any(not isinstance(value, str) or not value for value in identity):
                raise InputError("invalid_input_manifest", "Document identity is incomplete.")
            path = document.get("path")
            self._path(path, business_document=True)
            if identity in keys or path in paths:
                raise InputError("duplicate_input", "A document is listed more than once.")
            keys.add(identity)
            paths.add(path)
            if _time(document.get("available_at")) > as_of:
                raise InputError("future_input", "A document was unavailable at the judgment time.")
            self._verify(self._read(path, business_document=True), document)
        snapshot = {
            "dataset_version": index["dataset_version"], "case_key": case_key, "split": "development",
            **{field: state[field] for field in IDENTITY_FIELDS},
            "packet_id": packet["packet_id"], "packet_path": packet_path, "allowlist_path": allowlist_path,
            "packet_sha256": packet_hash, "allowlist_sha256": allowlist_hash,
            "registry_sha256": registry_hash, "index_sha256": index_hash,
            "documents": copy.deepcopy(documents),
        }
        return FrozenInput(**{**snapshot, "documents": tuple(snapshot["documents"]), "input_sha256": _hash(_canonical(snapshot))})
