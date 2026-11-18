"""주입 가능한 단계 실행기. 기본 단계는 의미 판단을 하지 않는 고정 응답이다.

각 단계는 ``call(previous_result, chunk_set) -> PacketResult`` 이다. 공통 계약의
``replace`` 로 새 결과를 만들며, 실행 ID와 모드·상태는 서비스 계층이 보관한다.
이 모듈은 HTTP·DB·LLM 클라이언트를 사용하지 않는다.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from optidocu.contracts import ChunkSet, PacketResult
from optidocu.contracts.validate import check_against_chunks
from optidocu.ingestion.build import serialize as chunk_set_bytes

StageCall = Callable[[PacketResult, ChunkSet], PacketResult]
EventCallback = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class RunContext:
    """서비스가 실행을 등록할 때 고정하는 정보. PacketResult 형식을 확장하지 않는다."""

    run_id: str
    input_snapshot: dict[str, Any]
    config: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Stage:
    name: str
    call: StageCall


class PipelineError(Exception):
    """원래 예외는 로컬 원인으로 보존하되 응답용 문구에 내부 경로를 넣지 않는다."""

    def __init__(self, stage: str, cause: Exception, code: str = "stage_failed"):
        self.stage = stage
        self.cause = cause
        self.code = code
        super().__init__(f"Pipeline failed at stage {stage}.")


def packet_bytes(result: PacketResult) -> bytes:
    """같은 단계 결과를 같은 UTF-8 바이트와 SHA256으로 저장하기 위한 정규화."""
    return (json.dumps(result.model_dump(mode="json"), ensure_ascii=False,
                       sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_IDENTITY_FIELDS = (
    "contract_version", "contract_type", "dataset_version", "case_key", "split",
    "packet_id", "packet_sha256", "world_id", "request_id", "request_rev", "stage",
    "as_of", "chunk_set_sha256",
)


def _initial_result(chunks: ChunkSet, digest: str) -> PacketResult:
    case_key = chunks.packet_id.removesuffix("-" + chunks.stage)
    return PacketResult(
        dataset_version=chunks.dataset_version, case_key=case_key,
        split="development" if case_key.startswith("D") else "evaluation",
        packet_id=chunks.packet_id, packet_sha256=chunks.packet_sha256,
        world_id=chunks.world_id, request_id=chunks.request_id,
        request_rev=chunks.request_rev, stage=chunks.stage, as_of=chunks.as_of,
        chunk_set_sha256=digest,
    )


def execute(
    chunk_set: ChunkSet,
    stages: Sequence[Stage] | None = None,
    on_event: EventCallback | None = None,
) -> PacketResult:
    """한 패킷을 순서대로 처리하고 검증된 마지막 결과를 반환한다.

    이벤트는 ``start/success/failure`` 이며 순번은 1부터 시작한다. 성공 이벤트의
    ``output`` 은 독립적인 JSON 사본이다. 이벤트 기록 실패도 실행 실패로 취급한다.
    한 단계라도 실패하면 다음 단계는 호출하지 않는다. DB 저장·재시도·워커 수명은
    이 함수의 호출자가 관리한다.
    """
    if stages is None:
        from optidocu.pipeline.stubs import fixed_stages
        stages = fixed_stages()
    stages = tuple(stages)
    names = [stage.name for stage in stages]
    if not names or len(set(names)) != len(names) or any(not n or not n.isidentifier() for n in names):
        raise ValueError("Pipeline needs nonempty, unique identifier stage names.")
    if any(not callable(stage.call) for stage in stages):
        raise TypeError("Every stage must have a callable implementation.")

    try:
        # Frozen models contain lists; validate/detach them before accepting injected code.
        original_chunks = ChunkSet.model_validate(chunk_set.model_dump())
        if original_chunks.failures:
            raise ValueError("Document ingestion has unresolved failures.")
        frozen_chunk_bytes = chunk_set_bytes(original_chunks)
        result = _initial_result(original_chunks, _sha(frozen_chunk_bytes))
        identity = tuple(getattr(result, field) for field in _IDENTITY_FIELDS)
    except Exception as exc:
        raise PipelineError("ingestion", exc, "invalid_pipeline_input") from exc

    for ordinal, step in enumerate(stages, 1):
        started = perf_counter()
        before = packet_bytes(result)
        common = {"name": step.name, "ordinal": ordinal, "input_sha256": _sha(before)}
        callback_failure = False
        try:
            if on_event is not None:
                callback_failure = True
                on_event({**common, "event": "start", "status": "running", "duration_ms": 0.0})
                callback_failure = False
            stage_input = PacketResult.model_validate_json(before)
            stage_chunks = ChunkSet.model_validate_json(frozen_chunk_bytes)
            candidate = step.call(stage_input, stage_chunks)
            if packet_bytes(stage_input) != before or chunk_set_bytes(stage_chunks) != frozen_chunk_bytes:
                raise ValueError("A stage mutated its input; return a new result with replace().")
            if not isinstance(candidate, PacketResult):
                raise TypeError("Stage output must be PacketResult.")
            # model_copy(update=...) can bypass validation, so revalidate even model instances.
            candidate = PacketResult.model_validate(candidate.model_dump())
            if tuple(getattr(candidate, field) for field in _IDENTITY_FIELDS) != identity:
                raise ValueError("A stage changed the frozen packet identity.")
            if check_against_chunks(candidate, original_chunks, _sha(frozen_chunk_bytes)):
                raise ValueError("Stage output cites a source outside the frozen input.")
            output = packet_bytes(candidate)
            if on_event is not None:
                callback_failure = True
                on_event({**common, "event": "success", "status": "succeeded",
                          "output": json.loads(output), "output_sha256": _sha(output),
                          "duration_ms": round((perf_counter() - started) * 1000, 3)})
                callback_failure = False
            result = candidate
        except Exception as exc:
            code = "event_callback_failed" if callback_failure else "stage_failed"
            message = "Stage event recording failed." if callback_failure else "Stage execution failed."
            if on_event is not None:
                try:
                    on_event({**common, "event": "failure", "status": "failed",
                              "duration_ms": round((perf_counter() - started) * 1000, 3),
                              "error": {"code": code, "message": message}})
                except Exception:
                    # Do not mask the original failing stage/recording operation.
                    pass
            raise PipelineError(step.name, exc, code) from exc
    return result
