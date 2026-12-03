"""Persisted work queue and run-scoped evidence access.

API and worker use independent sessions. A conditional database UPDATE claims a
queued job so two workers cannot execute the same run. No request-local
BackgroundTasks or daemon threads are used for analysis.
"""
from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from optidocu.backend import formats
from optidocu.backend.config import Settings
from optidocu.backend.db import (
    Document,
    ReviewRevision,
    RfqIntake,
    RfqIntakeDocument,
    Run,
    RunDocument,
    StageExecution,
)
from optidocu.backend.inputs import DatasetInputs
from optidocu.backend.storage import BlobStore, StorageError
from optidocu.contracts.common import CONTRACT_VERSION
from optidocu.contracts.validate import check_against_root
from optidocu.ingestion.build import build_chunk_set, serialize
from optidocu.ingestion.upload import LOADER_VERSION, UploadFile, filename_key, load_upload, relations
from optidocu.pipeline.runner import execute, packet_bytes

LOG = logging.getLogger(__name__)
STAGES = ("intake", "collection", "pre_submission")
INTAKE_NOTICE = "신규 RFQ를 접수 기록으로만 저장합니다. 이 접수로 분석 실행을 시작하는 기능은 아직 없습니다."
CHUNKS_NOTICE = ("업로드 파일의 조각과 원본 위치입니다. PDF·Excel·Word 조각의 줄 범위는 변환본 기준이고 원본 위치는 origins에 있습니다. "
                 "분석 실행에는 아직 연결하지 않았습니다.")
# Tolerated clock difference between the uploader and the server for received_at.
CLOCK_SKEW = timedelta(minutes=5)
MAIL_DEPTH = 3     # a mail, a mail forwarded inside it, and one more level; deeper mails are not expanded
ATTACHMENT_ISSUES = {
    "empty_document": "빈 파일", "upload_too_large": "파일 크기 제한 초과", "unsupported_format": "지원하지 않는 형식",
    "format_mismatch": "확장자와 내용이 맞지 않음", "duplicate_filename": "같은 이름의 다른 파일이 이미 있음",
    "intake_limit": "접수 한도(파일 수·전체 크기·전달 단계) 초과",
}


def now() -> datetime:
    return datetime.now(timezone.utc)


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def fingerprint(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def safe_filename(value: str) -> str:
    name = value.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if c.isprintable()).strip()
    return name[:240] if name not in ("", ".", "..") else "document.bin"


def _origin(origin) -> dict:
    return {key: list(value) if key == "bbox" else value for key, value in vars(origin).items() if value is not None}


def _optional(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def _reply_due(value: datetime | None) -> datetime | None:
    # A deadline may lie in the past (an overdue RFQ) or the future; only a timezone is required.
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ServiceError("reply_due_at_timezone_required", "회신 기한에는 시간대가 있어야 합니다.", 422)
    return value.astimezone(timezone.utc)


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


class ServiceError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, stage: str | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.stage = code, message, status, stage


class Backend:
    def __init__(self, settings: Settings, sessions):
        self.settings, self.sessions = settings, sessions
        self.store = BlobStore(settings.storage_root)
        self.inputs = DatasetInputs(settings.repository_root)

    def upload(self, filename: str, content: bytes, media_type: str | None = None) -> dict:
        if not content:
            raise ServiceError("empty_document", "빈 파일은 업로드할 수 없습니다.")
        if len(content) > self.settings.max_upload_bytes:
            raise ServiceError("upload_too_large", "업로드 크기 제한을 초과했습니다.", 413)
        blob = self.store.put_bytes(content)
        name = safe_filename(filename)
        with self.sessions.begin() as session:
            document = session.scalar(select(Document).where(Document.sha256 == blob.sha256, Document.filename == name))
            if document is None:
                document = Document(id=str(uuid4()), filename=name, media_type=media_type or "application/octet-stream",
                                    sha256=blob.sha256, storage_path=blob.relative_path, size=blob.size, created_at=now())
                session.add(document)
                session.flush()
            return self.document_view(document)

    @staticmethod
    def document_view(document: Document) -> dict:
        return {"id": document.id, "filename": document.filename, "media_type": document.media_type,
                "sha256": document.sha256, "size": document.size, "created_at": iso(document.created_at)}

    def create_intake(self, files: list[tuple[str, bytes]], *, customer: str | None = None,
                      customer_request_id: str | None = None, customer_request_rev: str | None = None,
                      received_at: datetime | None = None, note: str = "",
                      scope: tuple[str, str] | None = None, reply_due_at: datetime | None = None) -> dict:
        """Store a new RFQ (first file) and its attachments as one received intake.

        Every file is checked before anything is written, so a rejected intake leaves no record.
        """
        if len(files) > self.settings.max_intake_files:
            raise ServiceError("too_many_files", f"한 접수에는 파일을 {self.settings.max_intake_files}개까지 올릴 수 있습니다.")
        # Files inside an uploaded mail never reject the intake: an unusable one (a signature image,
        # an empty part, a copy of another upload) is left out and reported with the mail's chunks.
        embedded, _skipped = self._mail_attachments(files)
        files = [*files, *embedded]
        if len(files) > self.settings.max_intake_files:
            raise ServiceError("too_many_files", f"한 접수에는 파일을 {self.settings.max_intake_files}개까지 올릴 수 있습니다.")
        checked, seen = [], set()
        names = set()
        for position, (filename, content) in enumerate(files, 1):
            label = "RFQ 본문" if position == 1 else f"첨부 {position - 1}"
            if not content:
                raise ServiceError("empty_document", f"{label} 파일이 비어 있습니다.")
            if len(content) > self.settings.max_upload_bytes:
                raise ServiceError("upload_too_large", f"{label} 파일이 업로드 크기 제한을 초과했습니다.", 413)
            name = safe_filename(filename)
            try:
                found = formats.check(name, content)
            except formats.FormatError as exc:
                raise ServiceError(exc.code, f"{label}: {exc.message}", 415) from exc
            digest = hashlib.sha256(content).hexdigest()
            if digest in seen:
                raise ServiceError("duplicate_document", f"{label} 파일의 내용이 같은 접수의 다른 파일과 같습니다.")
            key = filename_key(name)
            if key in names:
                raise ServiceError("duplicate_filename", f"{label}: 같은 이름의 파일이 있습니다. 파일 이름을 바꿔 주세요.")
            names.add(key)
            seen.add(digest)
            checked.append((name, content, found))
        created = now()
        if received_at is None:
            received_at = created
        elif received_at.tzinfo is None or received_at.utcoffset() is None:
            raise ServiceError("received_at_timezone_required", "RFQ 수신 시각에는 시간대가 있어야 합니다.", 422)
        elif received_at > created + CLOCK_SKEW:
            raise ServiceError("received_at_in_future", "RFQ 수신 시각이 현재보다 늦습니다.", 422)
        # Same UTC form in the create response as in later reads from the database.
        received_at = received_at.astimezone(timezone.utc)
        reply_due_at = _reply_due(reply_due_at)
        blobs = [self.store.put_bytes(content) for _, content, _ in checked]
        with self.sessions.begin() as session:
            intake = RfqIntake(id=str(uuid4()), status="received", customer=_optional(customer),
                               company=scope[0] if scope else None, division=scope[1] if scope else None,
                               customer_request_id=_optional(customer_request_id),
                               customer_request_rev=_optional(customer_request_rev), note=note.strip(),
                               received_at=received_at, reply_due_at=reply_due_at, created_at=created)
            session.add(intake)
            session.flush()
            for ordinal, ((name, _, found), blob) in enumerate(zip(checked, blobs), 1):
                # Each intake keeps its own document identity even when stored bytes are shared.
                document = Document(id=str(uuid4()), filename=name, media_type=found.media_type, sha256=blob.sha256,
                                    storage_path=blob.relative_path, size=blob.size, created_at=created)
                session.add(document)
                session.flush()
                session.add(RfqIntakeDocument(intake_id=intake.id, document_id=document.id, ordinal=ordinal,
                                              role="rfq" if ordinal == 1 else "attachment", file_format=found.name))
            session.flush()
            return self._intake_view(session, intake)

    def _attachment_issue(self, name: str, content: bytes, digests: set[str], names: set[str]) -> str | None:
        if not content:
            return "empty_document"
        if len(content) > self.settings.max_upload_bytes:
            return "upload_too_large"
        try:
            formats.check(name, content)
        except formats.FormatError as exc:
            return exc.code
        if hashlib.sha256(content).hexdigest() in digests:
            return "duplicate_document"
        if filename_key(name) in names:
            return "duplicate_filename"
        return None

    def _mail_attachments(self, files: list[tuple[str, bytes]]) -> tuple[list[tuple[str, bytes]], list[tuple[str, str]]]:
        """Files carried by uploaded mails, including forwarded mails, within the intake limits.

        Returns (kept, skipped) where skipped holds (file name, reason). Nesting stops at MAIL_DEPTH.
        """
        from optidocu.ingestion.mail import attachments

        digests = {hashlib.sha256(content).hexdigest() for _, content in files}
        names = {filename_key(safe_filename(name)) for name, _ in files}
        count, total = len(files), sum(len(content) for _, content in files)
        kept, skipped = [], []
        queue = [(content, 1) for name, content in files if name.lower().endswith(".eml")]
        while queue:
            mail, depth = queue.pop(0)
            for raw_name, content in attachments(mail):
                name = safe_filename(raw_name)
                issue = self._attachment_issue(name, content, digests, names)
                if issue is None and (count >= self.settings.max_intake_files
                                      or total + len(content) > self.settings.max_intake_bytes):
                    issue = "intake_limit"
                if issue:
                    skipped.append((name, issue))
                    continue
                kept.append((name, content))
                digests.add(hashlib.sha256(content).hexdigest())
                names.add(filename_key(name))
                count, total = count + 1, total + len(content)
                if name.lower().endswith(".eml") and depth < MAIL_DEPTH:
                    queue.append((content, depth + 1))
        return kept, skipped

    def _mail_diagnostics(self, intake: dict) -> list[dict]:
        """Attachments a stored mail carries that are not documents of the intake, and why."""
        from optidocu.ingestion.mail import attachments

        registered = {d["sha256"] for d in intake["documents"]}
        names = {filename_key(d["filename"]) for d in intake["documents"]}
        notes = []
        for document in intake["documents"]:
            if document["file_format"] != "email":
                continue
            for raw_name, content in attachments(self._upload_file(document).content):
                if hashlib.sha256(content).hexdigest() in registered:
                    continue
                name = safe_filename(raw_name)
                issue = self._attachment_issue(name, content, set(), names) or "intake_limit"
                notes.append({"document_id": document["id"], "code": "attachment_not_registered", "origin": None,
                              "detail": f"{name}: {ATTACHMENT_ISSUES.get(issue, issue)} — 접수 문서로 분리하지 않았다"})
        return notes

    def _intake_view(self, session, intake: RfqIntake) -> dict:
        rows = session.execute(select(Document, RfqIntakeDocument)
                               .join(RfqIntakeDocument, RfqIntakeDocument.document_id == Document.id)
                               .where(RfqIntakeDocument.intake_id == intake.id).order_by(RfqIntakeDocument.ordinal))
        return {"id": intake.id, "status": intake.status, "customer": intake.customer,
                "company": intake.company, "division": intake.division,
                "customer_request_id": intake.customer_request_id, "customer_request_rev": intake.customer_request_rev,
                "note": intake.note, "received_at": iso(intake.received_at),
                "reply_due_at": iso(intake.reply_due_at), "created_at": iso(intake.created_at),
                "documents": [{**self.document_view(document), "ordinal": link.ordinal, "role": link.role,
                               "file_format": link.file_format} for document, link in rows],
                "notice": INTAKE_NOTICE}

    def intakes(self, limit: int) -> list[dict]:
        with self.sessions() as session:
            rows = session.scalars(select(RfqIntake).order_by(RfqIntake.created_at.desc(), RfqIntake.id).limit(limit))
            return [self._intake_view(session, intake) for intake in rows]

    def intake(self, intake_id: str) -> dict:
        with self.sessions() as session:
            intake = session.get(RfqIntake, intake_id)
            if not intake:
                raise ServiceError("intake_not_found", "RFQ 접수를 찾을 수 없습니다.", 404)
            return self._intake_view(session, intake)

    def set_reply_due(self, intake_id: str, reply_due_at: datetime | None) -> dict:
        """Record, change or clear (None) the customer's reply deadline of a received RFQ."""
        reply_due_at = _reply_due(reply_due_at)
        with self.sessions.begin() as session:
            intake = session.get(RfqIntake, intake_id)
            if not intake:
                raise ServiceError("intake_not_found", "RFQ 접수를 찾을 수 없습니다.", 404)
            intake.reply_due_at = reply_due_at
            session.flush()
            return self._intake_view(session, intake)

    def intake_original(self, intake_id: str, document_id: str) -> tuple[dict, bytes]:
        self.intake(intake_id)
        with self.sessions() as session:
            if not session.get(RfqIntakeDocument, (intake_id, document_id)):
                raise ServiceError("document_not_in_intake", "이 접수에 포함되지 않은 문서입니다.", 404)
            doc = session.get(Document, document_id)
            return self.document_view(doc), self.store.read(doc.storage_path, doc.sha256)

    def _upload_file(self, document: dict) -> UploadFile:
        data = self.store.read(self._storage_path(document["id"]), document["sha256"])
        return UploadFile(document["id"], document["filename"], document["file_format"], data)

    def _storage_path(self, document_id: str) -> str:
        with self.sessions() as session:
            return session.get(Document, document_id).storage_path

    def intake_chunks(self, intake_id: str) -> dict:
        """Chunks with source locations for every file of an intake, plus links between the files.

        The result depends only on the stored bytes and the loader version, so it is kept as a
        write-once artifact and read back on later requests.
        """
        intake = self.intake(intake_id)
        path = f"intakes/{intake_id}/chunks-{LOADER_VERSION}.json"
        try:
            return json.loads(self.store.read(path))
        except StorageError as exc:
            if exc.code != "blob_not_found":
                raise
        loaded = [load_upload(self._upload_file(document)) for document in intake["documents"]]
        found = relations(loaded)
        referenced = {r.to_document_id for r in found if r.to_document_id}
        documents = []
        for document, item in zip(intake["documents"], loaded):
            documents.append({"document_id": document["id"], "ordinal": document["ordinal"], "role": document["role"],
                              "file_format": document["file_format"], "filename": document["filename"],
                              "status": item.status, "reason": item.reason, "detail": item.detail, "title": item.title,
                              "header": item.header, "units": item.units, "chunk_count": len(item.located),
                              "referenced": document["id"] in referenced if document["role"] == "attachment" else None})
        payload = {
            "intake_id": intake_id, "loader_version": LOADER_VERSION, "contract_version": CONTRACT_VERSION,
            "documents": documents,
            "chunks": [{"document_id": item.document_id, "chunk": located.chunk.model_dump(mode="json"),
                        "origins": [_origin(o) for o in located.origins]}
                       for item in loaded for located in item.located],
            "relations": [{"kind": r.kind, "from_document_id": r.from_document_id, "chunk_id": r.chunk_id,
                           "to_document_id": r.to_document_id, "matched": r.matched} for r in found],
            "diagnostics": [{"document_id": item.document_id, "code": code, "origin": _origin(o) if o else None,
                             "detail": detail} for item in loaded for code, o, detail in item.notes]
                           + self._mail_diagnostics(intake),
            "notice": CHUNKS_NOTICE,
        }
        # A missing loader package is an environment problem, not a property of the file: do not keep it.
        if not any(item.reason == "loader_unavailable" for item in loaded):
            self.store.save_bytes(path, canonical(payload) + b"\n")
        return payload

    def intake_drawing(self, intake_id: str, document_id: str) -> tuple[dict, bytes]:
        """SVG 도면의 PNG 미리보기(출처 정보와 함께). 같은 원본 · 같은 그리기 도구 판이면 보관본을 다시 쓴다."""
        from optidocu.ingestion.drawing import RENDERER, DrawingError, render_png, text_nodes

        document = next((d for d in self.intake(intake_id)["documents"] if d["id"] == document_id), None)
        if document is None:
            raise ServiceError("document_not_in_intake", "이 접수에 포함되지 않은 문서입니다.", 404)
        if document["file_format"] != "svg":
            raise ServiceError("drawing_not_svg", "SVG 도면만 미리보기를 만듭니다.", 409)
        item = self._upload_file(document)
        base = f"intakes/{intake_id}/drawings/{document_id}-{RENDERER}"
        try:
            meta = json.loads(self.store.read(base + ".json"))
            png = self.store.read(base + ".png", meta["png_sha256"])
        except StorageError as exc:
            if exc.code != "blob_not_found":
                raise
            try:
                drawn = render_png(item.content)
            except DrawingError as error:
                raise ServiceError(error.code, str(error), 409 if error.code != "renderer_unavailable" else 503) from None
            png = drawn.pop("png")
            meta = {"document_id": document_id, "filename": document["filename"], **drawn,
                    "png_path": f"/api/v1/rfqs/{intake_id}/documents/{document_id}/drawing.png",
                    "text_nodes": text_nodes(item.content)}
            self.store.save_bytes(base + ".png", png)
            self.store.save_bytes(base + ".json", canonical(meta) + b"\n")
        return meta, png

    def intake_rendered(self, intake_id: str, document_id: str) -> str:
        """The text that chunk line ranges point into: the Markdown itself, or the PDF/Excel rendition."""
        document = next((d for d in self.intake(intake_id)["documents"] if d["id"] == document_id), None)
        if document is None:
            raise ServiceError("document_not_in_intake", "이 접수에 포함되지 않은 문서입니다.", 404)
        item = self._upload_file(document)
        if item.file_format == "markdown":
            return item.content.decode("utf-8-sig")
        loaded = load_upload(item)
        if loaded.rendered is None:
            raise ServiceError("rendered_not_available", "이 문서에는 변환본이 없습니다(건너뜀 또는 읽기 실패).", 409)
        return loaded.rendered

    def create_run(self, request) -> dict:
        frozen = self.inputs.load(request.case_key, request.stage)
        snapshot = frozen.to_dict()
        config = {"mode": "stub", "pipeline_version": "fixed-v1", "contract_version": CONTRACT_VERSION}
        run_id = str(uuid4())
        # Capture original bytes now; later original-view requests use this immutable snapshot.
        blobs = {}
        for item in frozen.documents:
            data = (self.settings.repository_root / item["path"]).read_bytes()
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise ServiceError("input_changed", "입력 문서가 검증 중 변경됐습니다.", 409)
            blobs[item["path"]] = self.store.put_bytes(data)
        with self.sessions.begin() as session:
            previous_id = str(request.previous_run_id) if request.previous_run_id else None
            index = STAGES.index(request.stage)
            if index == 0 and previous_id:
                raise ServiceError("unexpected_predecessor", "접수 실행에는 이전 실행을 지정하지 않습니다.")
            if index:
                previous = session.get(Run, previous_id) if previous_id else None
                if (previous is None or previous.status != "succeeded" or previous.case_key != request.case_key
                        or previous.stage != STAGES[index - 1] or previous.dataset_version != frozen.dataset_version):
                    raise ServiceError("previous_stage_required", "같은 사례의 직전 판단 시점이 성공한 실행 ID가 필요합니다.", 409)
            uploads = [session.get(Document, str(uid)) for uid in request.upload_ids]
            allowed_hashes = {d["sha256"] for d in frozen.documents}
            if any(d is None for d in uploads):
                raise ServiceError("document_not_found", "업로드 문서를 찾을 수 없습니다.", 404)
            if any(d.sha256 not in allowed_hashes for d in uploads):
                raise ServiceError("upload_not_in_packet", "업로드 문서가 선택한 개발 패킷의 허용 문서와 일치하지 않습니다.", 422)
            run = Run(id=run_id, case_key=request.case_key, stage=request.stage, status="queued", mode="stub",
                      dataset_version=frozen.dataset_version, packet_sha256=frozen.packet_sha256,
                      input_sha256=frozen.input_sha256, config_sha256=fingerprint(config), input_snapshot=snapshot,
                      config=config, previous_run_id=previous_id, created_at=now())
            session.add(run)
            session.flush()
            used_document_ids = set()
            for item in frozen.documents:
                blob = blobs[item["path"]]
                document = next((d for d in uploads if d.sha256 == blob.sha256 and d.id not in used_document_ids), None)
                if document is None:
                    document = Document(id=str(uuid4()), filename=Path(item["path"]).name,
                                        media_type=mimetypes.guess_type(item["path"])[0] or "application/octet-stream",
                                        sha256=blob.sha256, storage_path=blob.relative_path, size=blob.size, created_at=now())
                    session.add(document)
                    session.flush()
                source_key = "/".join(item[k] for k in ("world_id", "doc_id", "doc_revision"))
                session.add(RunDocument(run_id=run.id, document_id=document.id, source_key=source_key, source_path=item["path"]))
                used_document_ids.add(document.id)
            return self.run_view(run)

    @staticmethod
    def run_view(run: Run) -> dict:
        return {"id": run.id, "case_key": run.case_key, "stage": run.stage, "status": run.status,
                "mode": run.mode, "dataset_version": run.dataset_version, "packet_sha256": run.packet_sha256,
                "input_sha256": run.input_sha256, "config_sha256": run.config_sha256,
                "previous_run_id": run.previous_run_id, "created_at": iso(run.created_at),
                "started_at": iso(run.started_at), "finished_at": iso(run.finished_at), "error": run.error,
                "notice": "고정 응답으로 실행·저장 흐름을 검증하는 버전입니다. AI 판단과 성능평가는 수행하지 않습니다."}

    def get_run(self, run_id: str) -> dict:
        with self.sessions() as session:
            run = session.get(Run, run_id)
            if not run:
                raise ServiceError("run_not_found", "실행을 찾을 수 없습니다.", 404)
            value = self.run_view(run)
            value["steps"] = [{"name": s.name, "ordinal": s.ordinal, "status": s.status,
                               "input_sha256": s.input_sha256, "output_sha256": s.output_sha256,
                               "started_at": iso(s.started_at), "finished_at": iso(s.finished_at), "error": s.error}
                              for s in session.scalars(select(StageExecution).where(StageExecution.run_id == run_id)
                                                       .order_by(StageExecution.ordinal))]
            return value

    def result(self, run_id: str) -> dict:
        with self.sessions() as session:
            run = session.get(Run, run_id)
            if not run:
                raise ServiceError("run_not_found", "실행을 찾을 수 없습니다.", 404)
            if run.status != "succeeded":
                raise ServiceError("result_not_ready", "아직 성공한 결과가 없습니다.", 409)
            result = json.loads(self.store.read(run.result_path, run.result_sha256))
            return {"run_id": run_id, "mode": run.mode, "result": result, "sha256": run.result_sha256}

    def documents(self, run_id: str) -> list[dict]:
        self.get_run(run_id)
        with self.sessions() as session:
            rows = session.execute(select(Document, RunDocument).join(RunDocument, RunDocument.document_id == Document.id)
                                   .where(RunDocument.run_id == run_id).order_by(RunDocument.source_key))
            return [{**self.document_view(document), "source_key": link.source_key, "source_path": link.source_path}
                    for document, link in rows]

    def original(self, run_id: str, document_id: str) -> tuple[dict, bytes]:
        with self.sessions() as session:
            link = session.get(RunDocument, (run_id, document_id))
            if not link:
                raise ServiceError("document_not_allowed", "이 실행에서 열람할 수 없는 문서입니다.", 404)
            doc = session.get(Document, document_id)
            return self.document_view(doc), self.store.read(doc.storage_path, doc.sha256)

    def review(self, run_id: str) -> dict:
        self.get_run(run_id)
        with self.sessions() as session:
            row = session.scalar(select(ReviewRevision).where(ReviewRevision.run_id == run_id)
                                 .order_by(ReviewRevision.revision.desc()).limit(1))
            return {"run_id": run_id, "revision": row.revision if row else 0,
                    "content": row.content if row else None, "created_at": iso(row.created_at) if row else None}

    def save_review(self, run_id: str, request) -> dict:
        if self.get_run(run_id)["status"] != "succeeded":
            raise ServiceError("result_not_ready", "성공한 실행의 결과만 수정할 수 있습니다.", 409)
        try:
            with self.sessions.begin() as session:
                revision = session.scalar(select(func.max(ReviewRevision.revision)).where(ReviewRevision.run_id == run_id)) or 0
                if request.expected_revision != revision:
                    raise ServiceError("review_conflict", "검토 내용이 변경됐습니다. 최신 내용을 다시 불러오세요.", 409)
                row = ReviewRevision(id=str(uuid4()), run_id=run_id, revision=revision + 1,
                                     content={"draft_text": request.draft_text, "notes": request.notes}, created_at=now())
                session.add(row)
        except IntegrityError as exc:
            raise ServiceError("review_conflict", "다른 검토 수정과 충돌했습니다.", 409) from exc
        return self.review(run_id)

    def work_once(self, stages=None) -> str | None:
        with self.sessions() as session:
            candidates = list(session.scalars(select(Run.id).where(Run.status == "queued").order_by(Run.created_at).limit(20)))
        for run_id in candidates:
            with self.sessions.begin() as session:
                claimed = session.execute(update(Run).where(Run.id == run_id, Run.status == "queued")
                                          .values(status="running", started_at=now())).rowcount
            if claimed:
                self._execute(run_id, stages)
                return run_id
        return None

    def _execute(self, run_id: str, stages=None) -> None:
        current_step = "input"
        try:
            with self.sessions() as session:
                run = session.get(Run, run_id)
                case, stage, expected = run.case_key, run.stage, run.input_sha256
                recorded_snapshot = run.input_snapshot
                snapshot = {k: v for k, v in run.input_snapshot.items() if k != "input_sha256"}
                if (fingerprint(snapshot) != expected or recorded_snapshot.get("input_sha256") != expected
                        or fingerprint(run.config) != run.config_sha256
                        or any(getattr(run, key) != snapshot.get(key) for key in ("case_key", "stage", "dataset_version", "packet_sha256"))):
                    raise ServiceError("run_snapshot_changed", "등록된 입력 또는 설정 기록이 변경됐습니다.", 409, "input")
                if run.mode != "stub" or run.config != {"mode": "stub", "pipeline_version": "fixed-v1", "contract_version": CONTRACT_VERSION}:
                    raise ServiceError("unsupported_run_config", "이 워커가 지원하지 않는 실행 설정입니다.", 422, "input")
            frozen = self.inputs.load(case, stage)
            if frozen.input_sha256 != expected or frozen.to_dict() != recorded_snapshot:
                raise ServiceError("input_changed", "등록 후 입력 묶음이 변경됐습니다.", 409, "input")
            chunks, _stats = build_chunk_set(self.settings.repository_root, case, stage)
            if chunks.failures:
                raise ServiceError("ingestion_failed", "허용 문서 중 처리에 실패한 문서가 있습니다.", 422, "input")
            chunk_head = chunks.model_dump(mode="json")
            if any(chunk_head[key] != getattr(frozen, key) for key in (
                    "dataset_version", "packet_id", "packet_sha256", "world_id", "request_id", "request_rev", "stage", "as_of")):
                raise ServiceError("input_identity_mismatch", "문서 처리 결과의 입력 식별이 다릅니다.", 422, "input")
            chunk_documents = [{**doc["doc"], **{key: doc[key] for key in (
                "path", "sha256", "available_at", "effective_from", "effective_until")}} for doc in chunk_head["documents"]]
            expected_documents = [{key: doc[key] for key in chunk_documents[0]} for doc in frozen.documents] if chunk_documents else []
            if (len(chunk_documents) != len(frozen.documents)
                    or sorted(chunk_documents, key=lambda d: d["path"]) != sorted(expected_documents, key=lambda d: d["path"])):
                raise ServiceError("input_identity_mismatch", "문서 처리 결과가 허용 문서 목록과 다릅니다.", 422, "input")
            if self.inputs.load(case, stage).input_sha256 != expected:
                raise ServiceError("input_changed", "문서 처리 중 입력이 변경됐습니다.", 409, "input")
            self.store.save_bytes(f"runs/{run_id}/chunks.json", serialize(chunks))

            def event(value):
                nonlocal current_step
                current_step = value["name"]
                output = None
                if value["event"] == "success":
                    output = self.store.save_bytes(f"runs/{run_id}/{value['ordinal']:02d}-{current_step}.json", canonical(value["output"]) + b"\n")
                    if output.sha256 != value["output_sha256"]:
                        raise ServiceError("artifact_hash_mismatch", "단계 산출물 해시가 일치하지 않습니다.", 500, current_step)
                with self.sessions.begin() as session:
                    # A write locks SQLite as well as PostgreSQL until the stage
                    # record commits, so recovery cannot interleave after this guard.
                    active = session.execute(update(Run).where(Run.id == run_id, Run.status == "running")
                                             .values(status="running")).rowcount
                    if not active:
                        raise ServiceError("run_interrupted", "이미 종료된 실행입니다.", 409, current_step)
                    row = session.scalar(select(StageExecution).where(StageExecution.run_id == run_id,
                                                                      StageExecution.ordinal == value["ordinal"]))
                    if value["event"] == "start":
                        session.add(StageExecution(id=str(uuid4()), run_id=run_id, ordinal=value["ordinal"],
                                                   name=current_step, status="running", input_sha256=value["input_sha256"], started_at=now()))
                    elif row:
                        row.status, row.finished_at = value["status"], now()
                        row.error = value.get("error")
                        if output:
                            row.output_path, row.output_sha256 = output.relative_path, output.sha256

            result = execute(chunks, stages=stages, on_event=event)
            if check_against_root(result, self.settings.repository_root):
                raise ServiceError("source_validation_failed", "결과의 원문 인용 검증에 실패했습니다.", 422, "validation")
            final = self.store.save_bytes(f"runs/{run_id}/result.json", packet_bytes(result))
            with self.sessions.begin() as session:
                session.execute(update(Run).where(Run.id == run_id, Run.status == "running")
                                .values(status="succeeded", finished_at=now(), result_path=final.relative_path, result_sha256=final.sha256))
        except Exception as exc:
            # Persist stable error codes; filesystem paths and exception internals stay out of HTTP responses.
            code = getattr(exc, "code", "execution_failed")
            error = {"code": code, "stage": getattr(exc, "stage", None) or current_step,
                     "message": "분석 실행에 실패했습니다. 입력 무결성과 단계 구현을 확인하세요."}
            with self.sessions.begin() as session:
                changed = session.execute(update(Run).where(Run.id == run_id, Run.status == "running")
                                          .values(status="failed", error=error, finished_at=now())).rowcount
                if changed:
                    session.execute(update(StageExecution).where(StageExecution.run_id == run_id, StageExecution.status == "running")
                                    .values(status="failed", error=error, finished_at=now()))
            LOG.warning("run_failed run_id=%s code=%s stage=%s", run_id, code, error["stage"])

    def recover_run(self, run_id: str) -> None:
        """Operator action after the owning worker has stopped; no automatic retries."""
        with self.sessions.begin() as session:
            error = {"code": "worker_interrupted", "stage": "worker", "message": "중단된 실행입니다. 새 실행으로 다시 요청하세요."}
            changed = session.execute(update(Run).where(Run.id == run_id, Run.status == "running")
                                      .values(status="failed", error=error, finished_at=now())).rowcount
            if not changed:
                raise ServiceError("run_not_running", "실행 중인 작업만 중단 처리할 수 있습니다.", 409)
            session.execute(update(StageExecution).where(StageExecution.run_id == run_id, StageExecution.status == "running")
                            .values(status="failed", error=error, finished_at=now()))
