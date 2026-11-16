"""패킷 읽기 — 「이 판단 시점에 읽어도 되는 문서」 목록과 그 파일의 지문 대조(1.1.2 A2).

- 입력은 패킷(`manifests/packets/<사례>/<시점>.json`)이다. 정식 허용목록(`manifests/runtime-inputs/…`)은
  패킷이 적은 지문으로 확인하고 문서 목록 · 머리 칸이 같은지 대조만 한다. 다르면 그 패킷을 쓰지 않는다.
- 패킷의 `documents` 만 읽는다. 폴더를 훑지 않고 본문 링크도 따라가지 않는다(패킷 read_rule).
- 입력 제외 경로(작성 설명 · 평가 자료 · 등록부 · 파일 목록 · README · 운영 목록)는 패킷에 있어도 열지 않는다.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

DATA_ROOT = "datasets/automotive-rfq/"
PACKETS_DIR = DATA_ROOT + "manifests/packets"
ALLOWLIST_DIR = DATA_ROOT + "manifests/runtime-inputs/"
EXCLUDED_PREFIXES = (DATA_ROOT + "authoring/", DATA_ROOT + "evaluation/", DATA_ROOT + "manifests/")
EXCLUDED_NAMES = frozenset({"README.md"})
MEDIA = {".md": "markdown", ".svg": "svg"}
STAGES = ("intake", "collection", "pre_submission")
HEAD_FIELDS = ("world_id", "request_id", "request_rev", "stage", "as_of")
ENTRY_FIELDS = ("world_id", "doc_id", "doc_revision", "path", "sha256", "available_at", "effective_from", "effective_until")


class PacketError(ValueError):
    """패킷 자체를 믿을 수 없다 — 문서 한 건의 실패와 달리 그 패킷 전체를 멈춘다."""


@dataclass(frozen=True)
class Entry:
    """패킷의 문서 한 건 — 값은 패킷 그대로(문서 키 · 효력의 정본)."""

    world_id: str
    doc_id: str
    doc_revision: str
    path: str
    sha256: str
    available_at: str
    effective_from: str | None
    effective_until: str | None

    @property
    def key(self) -> str:
        return f"{self.world_id}/{self.doc_id}/{self.doc_revision}"


@dataclass(frozen=True)
class Packet:
    path: str
    sha256: str
    packet_id: str
    dataset_version: str
    world_id: str
    request_id: str
    request_rev: str
    stage: str
    as_of: str
    read_rule: str
    entries: tuple[Entry, ...]


@dataclass(frozen=True)
class Loaded:
    """읽고 지문까지 맞춘 문서. Markdown 이면 text 가 있다."""

    entry: Entry
    media: str
    data: bytes
    text: str | None = None


@dataclass(frozen=True)
class Problem:
    """읽지 못했거나 읽지 않은 문서 — 사유는 contracts 의 FailureReason 글자."""

    entry: Entry
    reason: str
    detail: str = ""


@dataclass
class Reader:
    """문서를 여는 곳은 여기 한 곳이다 — 연 경로를 모두 opened 에 남긴다(입력 제외 경로 열기 0 을 재는 데 쓴다)."""

    root: Path
    opened: list[str] = field(default_factory=list)

    def load(self, entry: Entry) -> Loaded | Problem:
        why = excluded_reason(entry.path)
        if why:
            return Problem(entry, "excluded_path", why)
        if not is_safe_path(self.root, entry.path):
            return Problem(entry, "bad_path", "데이터 폴더 밖이거나 경로 꼴이 틀렸다")
        media = MEDIA.get(PurePosixPath(entry.path).suffix.lower())
        if media is None:
            return Problem(entry, "unsupported_format", PurePosixPath(entry.path).suffix or "확장자 없음")
        full = self.root / entry.path
        try:        # 여는 · 읽는 중의 OSError(권한 · 입출력 오류 …)는 그 문서 한 건의 실패다 — 패킷 전체를 멈추지 않는다
            if not full.is_file():          # is_file 도 권한 오류(EACCES)면 OSError 를 낸다
                return Problem(entry, "not_found")
            self.opened.append(entry.path)
            data = full.read_bytes()
        except OSError as err:
            return Problem(entry, "read_error", f"{type(err).__name__}: {err.strerror or err}"[:200])
        digest = hashlib.sha256(data).hexdigest()
        if digest != entry.sha256:
            return Problem(entry, "sha_mismatch", f"패킷 {entry.sha256[:12]} · 파일 {digest[:12]}")
        if media != "markdown":
            return Loaded(entry, media, data)
        try:
            return Loaded(entry, media, data, data.decode("utf-8"))
        except UnicodeDecodeError as err:
            return Problem(entry, "decode_error", f"UTF-8 아님 · {err.start}바이트째")


def packet_path(case: str, stage: str) -> str:
    return f"{PACKETS_DIR}/{case}/{stage}.json"


def list_packets(root: Path) -> list[tuple[str, str]]:
    """저장소의 패킷 전부를 (사례, 시점)으로 — 사례 이름 차례 · 시점은 접수 → 취합 → 제출 전."""
    found = [(p.parent.name, p.stem) for p in (Path(root) / PACKETS_DIR).glob("*/*.json") if p.stem in STAGES]
    return sorted(found, key=lambda cs: (cs[0], STAGES.index(cs[1])))


def excluded_reason(path: str) -> str | None:
    for prefix in EXCLUDED_PREFIXES:
        if path.startswith(prefix):
            return f"입력 제외 경로 {prefix}"
    if PurePosixPath(path).name in EXCLUDED_NAMES:
        return "입력 제외 파일 README.md"
    return None


def is_safe_path(root: Path, path: str) -> bool:
    pure = PurePosixPath(path)
    if not path.startswith(DATA_ROOT) or "\\" in path or pure.is_absolute() or any(p in ("..", ".") for p in pure.parts):
        return False
    try:
        base = Path(root).resolve()
        return (base / path).resolve().is_relative_to(base)
    except (OSError, RuntimeError):     # 링크 고리(3.11 은 RuntimeError) · 권한 — 믿을 수 없는 경로다
        return False


def _read_json(root: Path, rel: str, what: str) -> tuple[dict, bytes]:
    full = Path(root) / rel
    try:            # 패킷 · 허용목록을 읽지 못하면 패킷 자체를 믿을 수 없다(종료 2)
        if not is_safe_path(root, rel) or not full.is_file():
            raise PacketError(f"{what}이 없다: {rel}")
        raw = full.read_bytes()
    except OSError as err:
        raise PacketError(f"{what}을 읽지 못했다: {rel} · {type(err).__name__}: {err.strerror or err}") from err
    try:
        return json.loads(raw.decode("utf-8")), raw
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise PacketError(f"{what}을 JSON 으로 읽지 못했다: {rel} · {err}") from err


def _entry(item: dict) -> Entry:
    if not isinstance(item, dict) or set(item) != set(ENTRY_FIELDS):
        raise PacketError(f"패킷 문서 칸이 규격과 다르다: {sorted(item) if isinstance(item, dict) else item!r}")
    return Entry(**{k: item[k] for k in ENTRY_FIELDS})


def read_packet(root: Path, case: str, stage: str) -> Packet:
    rel = packet_path(case, stage)
    data, raw = _read_json(root, rel, "패킷")
    missing = [k for k in ("packet_id", "read_rule", "source_allowlist", "documents", *HEAD_FIELDS) if k not in data]
    if missing:
        raise PacketError(f"패킷 칸이 없다: {missing}")
    source = data["source_allowlist"]
    if not isinstance(source, dict) or not str(source.get("path", "")).startswith(ALLOWLIST_DIR):
        raise PacketError("패킷의 source_allowlist 가 정식 허용목록 자리를 가리키지 않는다")
    allow, allow_raw = _read_json(root, source["path"], "허용목록")
    if hashlib.sha256(allow_raw).hexdigest() != source.get("sha256") or len(allow_raw) != source.get("bytes"):
        raise PacketError(f"허용목록 지문 · 크기가 패킷과 다르다: {source['path']}")
    differ = [k for k in HEAD_FIELDS if allow.get(k) != data[k]]
    if differ:
        raise PacketError(f"패킷과 허용목록의 머리 칸이 다르다: {differ}")
    if allow.get("documents") != data["documents"]:
        raise PacketError("패킷과 허용목록의 문서 목록이 다르다")
    if not allow.get("dataset_version"):
        raise PacketError("허용목록에 dataset_version 이 없다")
    if data["stage"] != stage or data["packet_id"] != f"{case}-{stage}":
        raise PacketError(f"패킷 이름과 내용이 다르다: {rel} · {data['packet_id']} · {data['stage']}")
    entries = tuple(_entry(item) for item in data["documents"])
    keys = [e.key for e in entries]
    if len(keys) != len(set(keys)):
        raise PacketError("패킷 안에서 문서 키가 겹친다")
    return Packet(
        path=rel, sha256=hashlib.sha256(raw).hexdigest(), packet_id=data["packet_id"],
        dataset_version=allow["dataset_version"], world_id=data["world_id"], request_id=data["request_id"],
        request_rev=data["request_rev"], stage=data["stage"], as_of=data["as_of"], read_rule=data["read_rule"],
        entries=entries,
    )


def load_documents(root: Path, packet: Packet) -> tuple[list[Loaded], list[Problem], list[str]]:
    """패킷 차례대로 문서를 읽는다 — (읽은 문서, 문제, 연 경로)."""
    reader = Reader(Path(root))
    loaded: list[Loaded] = []
    problems: list[Problem] = []
    for entry in packet.entries:
        got = reader.load(entry)
        (loaded if isinstance(got, Loaded) else problems).append(got)
    return loaded, problems, reader.opened
