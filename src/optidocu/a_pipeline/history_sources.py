"""Company import adapters. Routing examples come from recorded business acts."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path

from optidocu.a_pipeline.history import HistoryRecord, _utc
from optidocu.a_pipeline.retrieval import identifiers
from optidocu.backend.formats import check
from optidocu.backend.inputs import BASE, DatasetInputs, InputError
from optidocu.ingestion.history_views import project_history
from optidocu.ingestion.upload import UploadFile, load_upload

_MANIFEST = Path(__file__).resolve().parents[3] / "configs/a-pipeline/company-history.json"


def _file_records(content: bytes, metadata: dict, *, include_view: bool = True) -> list[HistoryRecord]:
    source = metadata["source"]
    # Use an internal parse handle so customers' identifiers can include spaces and Unicode.
    upload = UploadFile("DOC", Path(source).name, check(source, content).name, content)
    view = (project_history(content, source, metadata.get("case_id", ""))
            if include_view and upload.file_format == "markdown" and metadata["kind"] != "company_document" else None)
    loaded = load_upload(upload)
    if loaded.status != "processed" or not loaded.located:
        raise ValueError(f"No readable history evidence in {source}: {loaded.reason or 'empty'}.")
    header = loaded.header
    target = metadata.get("target") or next((header[k] for k in ("대상", "적용 대상", "요청행·대상") if k in header), "")
    kind = metadata["kind"]
    scope = metadata.get("scope_kind", "specific" if target else "unspecified")
    author = next((header[k].split("→", 1)[0].strip() for k in
                   ("작성자·역할", "작성자/발신", "작성/발신", "발신/작성", "작성·확인 역할") if k in header), "")
    dept = metadata.get("department") or (author if kind == "historical_reply" else "")
    # 머리말의 번호(요청번호 · 문서번호 · 대상) — 조각 글에는 없어서, 번호로 과거 사례를 부르는 질문이 찾게 따로 남긴다
    codes = tuple(identifiers("\n".join(str(value) for value in header.values())))
    # 머리말의 작성 · 발행일(머리말이 표인 문서도) — 사례 메타데이터의 기간 · 달
    stamp = next((header[k] for k in ("작성·발행", "작성/발행", "발행", "작성일", "발행일", "열람 가능") if header.get(k)), "")
    issued = metadata.get("issued") or (re.search(r"20\d{2}-\d{2}-\d{2}", str(stamp)) or [""])[0]
    records = []
    for located in loaded.located:
        chunk = located.chunk
        location = str(chunk.locator)
        origins = [asdict(origin) for origin in located.origins if origin.kind != "lines"]
        if origins:
            physical = [{k: v for k, v in item.items() if v is not None} for item in origins]
            location += " " + json.dumps(physical, ensure_ascii=False, separators=(",", ":"))
        title = metadata.get("title") or loaded.title or Path(source).name
        if chunk.section:
            title += " / " + " / ".join(chunk.section)
        records.append(HistoryRecord(**{**metadata, "locator": location, "title": title, "piece": chunk.kind,
                                        "codes": codes, "issued": issued,
                                        "target": target, "scope_kind": scope, "department": dept, "text": chunk.text}))
    records[0]._view_document = view
    return records


def load_company_files(directory: Path | str, documents: list[dict]) -> list[HistoryRecord]:
    """Load complete files declared by a company. No item-level routing labels are needed.

    Each document supplies source (relative filename), doc_id, revision, kind,
    availability and case_id for historical records. Department and target are optional.
    """
    root = Path(directory).resolve(strict=True)
    records = []
    for document in documents:
        path = Path(document["source"])
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Company source must be relative to the import directory.")
        resolved = (root / path).resolve(strict=True)
        if not resolved.is_relative_to(root) or not resolved.is_file():
            raise ValueError("Company source must be a file within the import directory.")
        records.extend(_file_records(resolved.read_bytes(), document))
    return records


class _SnapshotFiles(DatasetInputs):
    """Allow the existing dataset verifier to read a separately mounted dataset root."""
    def __init__(self, path: Path):
        path = path.resolve(strict=True)
        self.standalone = (path / "manifests/stage-input-index.json").is_file()
        super().__init__(path)

    def _path(self, relative_path, *, business_document=False):
        checked = super()._path(relative_path, business_document=business_document)
        if not self.standalone:
            return checked
        mounted = self.root / Path(relative_path).relative_to(BASE)
        self._check_components(mounted)
        return mounted


def load_frozen_history(dataset_root: Path, case_key: str | None = None) -> list[HistoryRecord]:
    """Import only explicitly selected H-case and company files; never scenario answers."""
    reader = _SnapshotFiles(dataset_root)
    manifest = json.loads(_MANIFEST.read_bytes())
    kinds = {source: kind for kind, sources in manifest["sources"].items() for source in sources}
    reference_path = f"{BASE}/{manifest['reference']}"
    try:
        reference = reader._read(reference_path)
    except InputError as exc:
        if exc.code != "input_not_found":
            raise
        # AWS distributes an allowlisted subset without the operator snapshot.
        # Only this hash-pinned inventory may come from the application checkout.
        reference = _SnapshotFiles(_MANIFEST.parents[2])._read(reference_path)
    if hashlib.sha256(reference).hexdigest() != manifest["reference_sha256"]:
        raise ValueError("Company reference snapshot has changed.")
    snapshot = json.loads(reference)
    by_path = {d["path"]: d for d in snapshot["documents"]}
    if not kinds.keys() <= by_path.keys():
        raise ValueError("Company import manifest includes a source outside its pinned snapshot.")
    if case_key is not None:
        # A benchmark run has its own strictly smaller allowlist at a particular stage.
        packet = reader.load(case_key, "intake")
        allowed = {d["path"]: d["sha256"] for d in packet.documents}
        kinds = {p: k for p, k in kinds.items() if allowed.get(p) == by_path[p]["sha256"]}
    result = []
    for source, kind in kinds.items():
        ref = by_path[source]
        if _utc(ref["available_at"]) > _utc(snapshot["as_of"]):
            raise ValueError("Selected company history postdates its snapshot.")
        try:
            content = reader._read(source, business_document=True)
        except InputError as exc:
            raise ValueError(f"Cannot read registered company source {source}: {exc.code}") from exc
        reader._verify(content, ref)
        parts = Path(source).parts
        if not (parts[2] == "company-a" or (parts[2] == "histories" and parts[3].startswith("H"))):
            raise ValueError("Selected dataset file is not a company or historical business record.")
        metadata = {k: ref[k] for k in ("doc_id", "available_at", "effective_from", "effective_until")}
        metadata.update(kind=kind, source=source, revision=ref["doc_revision"],
                        case_id=parts[3] if parts[2] == "histories" else "")
        scope = manifest.get("document_scope", {}).get(source, {})
        if scope.get("target") and scope["target"] not in content.decode("utf-8-sig"):
            raise ValueError(f"Registered target is absent from source {source}.")
        # E scenario packets are never material for cross-case views, including their H attachments.
        result.extend(_file_records(content, {**metadata, **scope}, include_view=not (case_key or "").startswith("E")))
    return result
