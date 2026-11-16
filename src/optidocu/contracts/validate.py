"""형식 검사 — 파일 하나가 공통 구조에 맞는가, 맞지 않으면 어느 칸이 왜 틀렸는가.

세 겹이다.
1. 모델 검증 — 판 번호(contract_version) · 파일 종류(contract_type)를 보고 그 모델(ChunkSet · PacketResult)로 읽는다.
2. 조각 묶음 대조(--chunks) — 패킷 단위 결과의 원문 인용이 같은 패킷의 1.1.2 조각 묶음에 있는 문서 · 조각인가.
   근거 · 근거 대조의 효력 판정(in_effect)은 근거가 적은 날짜가 아니라 **문서 정보**의 효력 기간과 판단 시각으로 다시 잰다.
3. 원문 대조(--root) — 인용한 파일의 지문 · 줄 수 · 인용 글 · 요구 ID 의 자리가 저장소의 원문과 같은가.
   패킷 단위 결과는 저장소의 패킷(manifests/packets)과도 대조한다 — 머리 칸 · 지문 · 문서가 패킷에 있는가 · 효력 판정.
   (팀원 리뷰 2026-11-16 1.1.1 ① — 근거의 기간을 비운 채 「효력 있음」을 주면 세 겹을 모두 지났다)
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from optidocu.contracts.common import CONTRACT_VERSION, effect_status, in_effect
from optidocu.contracts.documents import ChunkSet
from optidocu.contracts.evidence import SourceSpan
from optidocu.contracts.requirements import id_head
from optidocu.contracts.results import PacketResult

MODELS: dict[str, type[BaseModel]] = {"chunk_set": ChunkSet, "packet_result": PacketResult}

_PLAIN = {
    "missing": "칸이 없다",
    "extra_forbidden": "모르는 칸이다(공통 구조에 없는 이름)",
    "string_too_short": "비어 있다",
    "too_short": "하나 이상 있어야 한다",
    "string_type": "글자(문자열)여야 한다",
    "int_type": "정수여야 한다",
    "int_parsing": "정수여야 한다",
    "float_type": "수여야 한다",
    "finite_number": "유한한 수여야 한다(nan · inf 안 됨)",
    "bool_type": "참 · 거짓이어야 한다",
    "list_type": "목록이어야 한다",
    "dict_type": "객체여야 한다",
    "model_type": "객체여야 한다",
    "datetime_type": "시각이어야 한다",
    "datetime_parsing": "시각 꼴(ISO 8601)이 아니다",
    "datetime_from_date_parsing": "시각 꼴(ISO 8601)이 아니다",
    "timezone_aware": "시간대(+09:00)가 붙어 있어야 한다",
    "greater_than_equal": "너무 작다",
}


@dataclass(frozen=True)
class Problem:
    """틀린 곳 하나 — 칸의 자리(loc)와 까닭(msg)."""

    loc: str
    msg: str

    def __str__(self) -> str:
        return f"{self.loc}: {self.msg}" if self.loc else self.msg


@dataclass
class Report:
    """파일 하나의 검사 결과."""

    path: str
    kind: str | None = None
    model: BaseModel | None = None
    problems: list[Problem] = field(default_factory=list)
    unreadable: bool = False

    @property
    def ok(self) -> bool:
        return not self.problems and not self.unreadable


def _loc(parts) -> str:
    out = ""
    for p in parts:
        out += f"[{p}]" if isinstance(p, int) else (f".{p}" if out else str(p))
    return out


def _msg(err: dict) -> str:
    kind, ctx = err.get("type", ""), err.get("ctx") or {}
    if kind == "value_error":
        text = str(ctx.get("error", err.get("msg", "")))
    elif kind == "string_pattern_mismatch":
        text = f"꼴이 맞지 않는다(정규식 {ctx.get('pattern')})"
    elif kind == "literal_error":
        text = f"허용된 값이 아니다 — {ctx.get('expected')}"
    elif kind in _PLAIN:
        text = _PLAIN[kind]
    else:
        text = err.get("msg", kind)
    if kind not in ("missing", "value_error") and "input" in err and not isinstance(err["input"], (dict, list)):
        text += f" — 입력 {err['input']!r:.60}"
    return text


def check_data(data: object) -> Report:
    """JSON 값 하나 → 모델 검증 결과."""
    rep = Report(path="")
    if not isinstance(data, dict):
        rep.problems.append(Problem("", "맨 위가 JSON 객체가 아니다"))
        return rep
    version, kind = data.get("contract_version"), data.get("contract_type")
    rep.kind = kind if kind in MODELS else None
    if version != CONTRACT_VERSION:
        rep.problems.append(Problem("contract_version", f"판이 {version!r} 이다 — 이 코드는 {CONTRACT_VERSION!r} 만 받는다"
                                    " · 판이 바뀌었으면 그 파일을 만든 단계를 다시 돌린다(README 「판 바꾸기」)"))
    if kind not in MODELS:
        rep.problems.append(Problem("contract_type", f"파일 종류가 {kind!r} 이다 — {' · '.join(MODELS)} 가운데 하나"))
    if rep.problems:
        return rep
    try:
        rep.model = MODELS[kind].model_validate(data)
    except ValidationError as err:
        rep.problems.extend(Problem(_loc(e["loc"]) or "(맨 위)", _msg(e)) for e in err.errors())
    return rep


def _spans(result: PacketResult):
    for i, r in enumerate(result.requirements):
        yield f"requirements[{i}].source", r.source, r
    for i, e in enumerate(result.evidence):
        yield f"evidence[{i}].source", e.source, e


def check_against_chunks(result: PacketResult, chunk_set: ChunkSet, chunk_set_sha256: str | None = None) -> list[Problem]:
    """패킷 단위 결과 ↔ 같은 패킷의 조각 묶음 — 머리 칸이 같고, 인용한 문서 · 조각이 그 묶음에 있는가."""
    out: list[Problem] = []
    for name in ("dataset_version", "packet_id", "packet_sha256", "world_id", "request_id", "request_rev", "stage", "as_of"):
        if getattr(result, name) != getattr(chunk_set, name):
            out.append(Problem(name, f"조각 묶음과 다르다: {getattr(result, name)!s} ≠ {getattr(chunk_set, name)!s}"))
    if result.chunk_set_sha256 and chunk_set_sha256 and result.chunk_set_sha256 != chunk_set_sha256:
        out.append(Problem("chunk_set_sha256", "적어 둔 조각 묶음 지문이 대조한 파일과 다르다"))
    docs = {d.doc.key: d for d in chunk_set.documents}
    chunks = {c.chunk_id for c in chunk_set.chunks}
    for loc, span, owner in _spans(result):
        meta = docs.get(span.doc.key)
        if meta is None:
            out.append(Problem(f"{loc}.doc", f"이 패킷에 없는 문서다: {span.doc.key}"))
            continue
        if (span.path, span.sha256) != (meta.path, meta.sha256):
            out.append(Problem(loc, f"경로 · 지문이 패킷의 문서 정보와 다르다: {span.path}"))
        missing = [c for c in span.chunk_ids if c not in chunks]
        if missing:
            out.append(Problem(f"{loc}.chunk_ids", f"조각 묶음에 없는 조각이다: {missing[:3]}"))
        base = loc.rsplit(".", 1)[0]
        for name in ("effective_from", "effective_until", "target"):
            mine = getattr(owner, name, None)
            if mine is not None and mine != getattr(meta, name):
                out.append(Problem(f"{base}.{name}", f"패킷의 문서 정보와 다르다: {mine!s} ≠ {getattr(meta, name)!s}"))
        declared = getattr(owner, "effective_status", None)
        doc_status = effect_status(meta.effective_from, meta.effective_until, meta.effective_status)
        if declared is not None and declared != doc_status:
            out.append(Problem(f"{base}.effective_status", f"문서 정보의 효력 기간 뜻과 다르다: {declared} ≠ {doc_status}"))
        out.extend(_effect_problems(result, chunk_set.as_of, owner, base,
                                    (meta.effective_from, meta.effective_until, meta.effective_status), "문서 정보"))
    return out


def _effect_problems(result: PacketResult, as_of, owner, base: str, period: tuple, source: str) -> list[Problem]:
    """근거(owner)의 효력 판정과, 그 근거를 대조한 점검(evidence_checks)의 효력 판정을 period(문서의 기간)로 다시 잰다."""
    if not hasattr(owner, "evidence_id"):
        return []
    want = in_effect(as_of, *period)
    out = []
    if owner.in_effect is not None and owner.in_effect != want:
        out.append(Problem(f"{base}.in_effect", f"효력 판정({owner.in_effect})이 {source}의 효력 기간 · 판단 시각과 다르다(맞는 값 {want})"))
    for i, c in enumerate(result.checks):
        for k, ec in enumerate(c.evidence_checks):
            if ec.evidence_id == owner.evidence_id and ec.in_effect is not None and ec.in_effect != want:
                out.append(Problem(f"checks[{i}].evidence_checks[{k}].in_effect",
                                   f"근거 {ec.evidence_id} 의 효력 판정({ec.in_effect})이 {source}의 효력 기간 · 판단 시각과 다르다(맞는 값 {want})"))
    return out


def _lines(path: Path) -> tuple[str, list[str]]:
    data = path.read_bytes()
    text = data.decode("utf-8").split("\n")
    return hashlib.sha256(data).hexdigest(), text[:-1] if text and text[-1] == "" else text


def _check_span(root: Path, loc: str, span: SourceSpan, cache: dict) -> tuple[list[Problem], list[str] | None]:
    path = root / span.path
    if span.path not in cache:
        cache[span.path] = _lines(path) if path.is_file() else None
    got = cache[span.path]
    if got is None:
        return [Problem(f"{loc}.path", f"저장소에 없는 파일이다: {span.path}")], None
    sha, lines = got
    out = []
    if sha != span.sha256:
        out.append(Problem(f"{loc}.sha256", "파일 지문이 다르다 — 인용한 뒤 원문이 바뀌었다"))
    if span.locator.end > len(lines):
        out.append(Problem(f"{loc}.locator", f"원문 위치가 문서 끝을 넘는다: {span.locator} > L{len(lines)}"))
        return out, None
    segment = lines[span.locator.start - 1:span.locator.end]
    if span.literal not in "\n".join(segment):
        out.append(Problem(f"{loc}.literal", f"인용 글이 원문 {span.locator} 에 없다: {span.literal[:40]!r}"))
    return out, segment


def check_against_root(obj: BaseModel, root: Path) -> list[Problem]:
    """원문 대조 — 저장소 뿌리(root)의 파일로 지문 · 줄 수 · 인용 글 · 요구 ID 자리를 다시 잰다."""
    root, out, cache = Path(root), [], {}
    if isinstance(obj, PacketResult):
        out.extend(_check_packet(obj, root))
        for loc, span, owner in _spans(obj):
            problems, segment = _check_span(root, loc, span, cache)
            out.extend(problems)
            if segment and hasattr(owner, "id_form"):
                first = segment[0].strip()
                rid = owner.requirement_id
                if owner.id_form == "paragraph_line":
                    if first.startswith("|"):
                        out.append(Problem(loc, f"문단 꼴 요구 {rid} 의 원문 줄이 표 행이다"))
                else:
                    head = id_head(first)
                    if not (head == rid or head.startswith(rid + ":")):
                        out.append(Problem(loc, f"원문 줄의 머리가 요구 ID {rid} 가 아니다: {head[:20]!r}"))
    elif isinstance(obj, ChunkSet):
        for i, meta in enumerate(obj.documents):
            path = root / meta.path
            if not path.is_file():
                out.append(Problem(f"documents[{i}].path", f"저장소에 없는 파일이다: {meta.path}"))
            elif hashlib.sha256(path.read_bytes()).hexdigest() != meta.sha256:
                out.append(Problem(f"documents[{i}].sha256", f"파일 지문이 다르다: {meta.path}"))
    return out


def _check_packet(result: PacketResult, root: Path) -> list[Problem]:
    """패킷 단위 결과 ↔ 저장소의 패킷(manifests/packets/<사례>/<시점>.json) — 머리 칸 · 지문 · 인용 문서가 패킷에 있는가 ·
    효력 판정(패킷의 효력 칸이 정본이다 · 1.1.2 결정 「데이터 3」). 패킷은 문서 처리와 같은 읽기(read_packet)로 연다."""
    from optidocu.ingestion.packet import PacketError, read_packet      # 공통 구조 → 문서 처리 방향은 이 대조에서만

    try:
        packet = read_packet(root, result.case_key, result.stage)
    except PacketError as err:
        return [Problem("packet_id", f"저장소의 패킷과 대조하지 못했다 — {err}")]
    out = []
    head = {"dataset_version": packet.dataset_version, "packet_id": packet.packet_id, "packet_sha256": packet.sha256,
            "world_id": packet.world_id, "request_id": packet.request_id, "request_rev": packet.request_rev}
    for name, want in head.items():
        if getattr(result, name) != want:
            out.append(Problem(name, f"저장소의 패킷과 다르다: {getattr(result, name)!s} ≠ {want}"))
    if result.as_of != _kst(packet.as_of):
        out.append(Problem("as_of", f"저장소의 패킷과 다르다: {result.as_of.isoformat()} ≠ {packet.as_of}"))
    entries = {e.key: e for e in packet.entries}
    for loc, span, owner in _spans(result):
        entry = entries.get(span.doc.key)
        if entry is None:
            out.append(Problem(f"{loc}.doc", f"저장소의 패킷에 없는 문서다: {span.doc.key}"))
            continue
        period = tuple(_kst(v) for v in (entry.effective_from, entry.effective_until)) + (None,)
        out.extend(_effect_problems(result, result.as_of, owner, loc.rsplit(".", 1)[0], period, "패킷"))
    return out


def _kst(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def load_json(path: Path) -> tuple[object | None, str | None]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, "파일이 없다"
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        return None, f"JSON 으로 읽을 수 없다 — {err}"
    except OSError as err:
        return None, f"읽을 수 없다 — {err}"


def check_file(path: Path, chunks: Path | None = None, root: Path | None = None) -> Report:
    """파일 하나 — 모델 검증 + (주면) 조각 묶음 대조 · 원문 대조."""
    data, err = load_json(path)
    if err:
        return Report(path=str(path), problems=[Problem("", err)], unreadable=True)
    rep = check_data(data)
    rep.path = str(path)
    if rep.model is None:
        return rep
    if chunks is not None and isinstance(rep.model, PacketResult):
        target = Path(chunks) / f"{rep.model.packet_id}.json" if Path(chunks).is_dir() else Path(chunks)
        cdata, cerr = load_json(target)
        crep = check_data(cdata) if not cerr else Report(path=str(target), problems=[Problem("", cerr)])
        if not isinstance(crep.model, ChunkSet):
            rep.problems.append(Problem("(조각 묶음)", f"{target}: " + "; ".join(map(str, crep.problems[:3]))))
            rep.unreadable = bool(cerr)
        else:
            sha = hashlib.sha256(target.read_bytes()).hexdigest()
            rep.problems.extend(check_against_chunks(rep.model, crep.model, sha))
    if root is not None:
        rep.problems.extend(check_against_root(rep.model, Path(root)))
    return rep


def summary(rep: Report) -> str:
    m = rep.model
    if isinstance(m, ChunkSet):
        return f"chunk_set {m.packet_id} · 문서 {len(m.documents)} · 조각 {len(m.chunks)}"
    if isinstance(m, PacketResult):
        return (f"packet_result {m.packet_id} · 요구 {len(m.requirements)} · 근거 {len(m.evidence)}"
                f" · 초안 {len(m.drafts)} · 점검 {len(m.checks)}")
    return rep.kind or "알 수 없는 종류"
