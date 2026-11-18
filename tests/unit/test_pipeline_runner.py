"""실행 틀의 순서·실패·불변성. 평가 답안을 읽지 않는 독립 합성 입력을 사용한다."""

import copy
import hashlib

import pytest

from optidocu.contracts import Chunk, ChunkSet, DocRef, DocumentMeta, LineSpan, LoadFailure, PacketResult
from optidocu.ingestion.build import serialize
from optidocu.pipeline import PipelineError, RunContext, Stage, execute, packet_bytes


def chunks():
    doc = DocRef(world_id="SCN-D01", doc_id="REQ-DEMO-1", doc_revision="01")
    locator = LineSpan(start=3, end=3)
    return ChunkSet(
        dataset_version="synthetic-test", packet_id="D01-intake", packet_sha256="a" * 64,
        world_id="SCN-D01", request_id="REQ-DEMO", request_rev="01", stage="intake",
        as_of="2025-10-01T09:00:00+09:00",
        documents=[DocumentMeta(
            doc=doc, path="datasets/automotive-rfq/rfqs/D01/demo.md", sha256="b" * 64,
            media="markdown", available_at="2025-10-01T09:00:00+09:00",
        )],
        chunks=[Chunk.make(doc, locator, kind="paragraph", text="합성 입력의 본문입니다.")],
    )


def test_fixed_pipeline_is_valid_reproducible_and_explicitly_not_ai():
    source = chunks()
    source_before = serialize(source)
    events = []
    first = execute(source, on_event=events.append)
    second = execute(source)
    assert packet_bytes(first) == packet_bytes(second)
    assert PacketResult.model_validate_json(packet_bytes(first)) == first
    assert first.chunk_set_sha256 == hashlib.sha256(source_before).hexdigest()
    assert serialize(source) == source_before
    assert first.requirements[0].text.startswith("[STUB]")
    assert first.drafts[0].generation.method == "fixed"
    assert first.drafts[0].review_status == "미확인"
    assert first.checks[0].supported_status is None
    assert first.checks[0].checker.method == "fixed"
    assert [event["event"] for event in events] == ["start", "success"] * 5
    assert [event["name"] for event in events[::2]] == ["extraction", "retrieval", "assessment", "draft", "validation"]
    for event in events:
        assert event["duration_ms"] >= 0
    for event in events[1::2]:
        snapshot = PacketResult.model_validate(event["output"])
        assert event["output_sha256"] == hashlib.sha256(packet_bytes(snapshot)).hexdigest()
    assert events[1]["output"]["drafts"] == []
    assert events[-1]["output"]["drafts"]


def test_custom_functions_are_injected_and_receive_prior_output():
    seen = []

    def step(result, source):
        seen.append((result.packet_id, source.packet_id))
        return result.replace()

    result = execute(chunks(), stages=[Stage("first", step), Stage("second", step)])
    assert seen == [("D01-intake", "D01-intake")] * 2
    assert result.requirements == []


def test_failure_stops_next_stage_and_records_safe_error():
    calls, events = [], []

    def fail(result, source):
        calls.append("bad")
        raise OSError("secret /private/path and credentials")

    def never(result, source):
        calls.append("never")
        return result

    with pytest.raises(PipelineError) as raised:
        execute(chunks(), stages=[Stage("bad", fail), Stage("never", never)], on_event=events.append)
    assert calls == ["bad"]
    assert raised.value.stage == "bad"
    assert isinstance(raised.value.cause, OSError)
    assert "private" not in str(raised.value)
    assert events[-1]["event"] == "failure"
    assert events[-1]["error"] == {"code": "stage_failed", "message": "Stage execution failed."}


def test_identity_cannot_be_changed_by_a_valid_new_packet():
    def alter(result, source):
        return result.replace(dataset_version="different")

    with pytest.raises(PipelineError, match="change"):
        execute(chunks(), stages=[Stage("change", alter)])


def test_unvalidated_model_copy_is_not_trusted():
    def invalid(result, source):
        return result.model_copy(update={"contract_version": "wrong"})

    with pytest.raises(PipelineError):
        execute(chunks(), stages=[Stage("bad_contract", invalid)])


def test_mutating_input_lists_fails_and_leaves_caller_data_unchanged():
    original = chunks()
    before = serialize(original)

    def mutate(result, source):
        source.chunks.clear()
        return result

    with pytest.raises(PipelineError):
        execute(original, stages=[Stage("mutate", mutate)])
    assert serialize(original) == before


def test_mutating_result_lists_is_rejected():
    requirement = execute(chunks()).requirements[0]

    def mutate(result, source):
        result.requirements.append(requirement)
        return result

    with pytest.raises(PipelineError):
        execute(chunks(), stages=[Stage("mutate", mutate)])


def test_callback_receives_detached_snapshot():
    def callback(event):
        if "output" in event:
            event["output"]["dataset_version"] = "changed-by-observer"
            event["output"]["requirements"].clear()

    result = execute(chunks(), on_event=callback)
    assert result.dataset_version == "synthetic-test"
    assert result.requirements


@pytest.mark.parametrize("when", ["start", "success"])
def test_callback_failure_stops_execution_and_is_not_swallowed(when):
    events, calls = [], []

    def callback(event):
        events.append(copy.deepcopy(event))
        if event["event"] == when:
            raise OSError("disk full")

    def step(result, source):
        calls.append("step")
        return result.replace()

    with pytest.raises(PipelineError) as raised:
        execute(chunks(), stages=[Stage("one", step), Stage("two", step)], on_event=callback)
    assert raised.value.code == "event_callback_failed"
    assert raised.value.stage == "one"
    assert calls == ([] if when == "start" else ["step"])
    assert events[-1]["event"] == "failure"


def test_even_failing_failure_callback_preserves_original_cause():
    def callback(event):
        raise RuntimeError("callback is down")

    with pytest.raises(PipelineError) as raised:
        execute(chunks(), on_event=callback)
    assert isinstance(raised.value.cause, RuntimeError)
    assert str(raised.value.cause) == "callback is down"


def test_ingestion_failure_is_not_silently_ignored():
    source = chunks()
    source = ChunkSet.model_validate({
        **source.model_dump(),
        "failures": [LoadFailure(path="missing.md", reason="not_found")],
    })
    with pytest.raises(PipelineError) as raised:
        execute(source)
    assert raised.value.stage == "ingestion"
    assert raised.value.code == "invalid_pipeline_input"


def test_invalid_stage_list_rejected_before_callbacks():
    noop = lambda result, source: result.replace()
    for stages in ([], [Stage("x", noop), Stage("x", noop)], [Stage("bad/name", noop)]):
        with pytest.raises(ValueError):
            execute(chunks(), stages=stages)


def test_run_context_is_separate_from_packet_contract():
    context = RunContext(run_id="run-1", input_snapshot={"case_key": "D01"})
    assert context.config == {}
    assert "run_id" not in execute(chunks()).model_dump()


def test_output_cannot_reference_a_document_outside_its_input():
    template = execute(chunks()).requirements[0]

    def foreign(result, source):
        data = template.model_dump()
        data["source"]["path"] = "datasets/automotive-rfq/evaluation/answer.json"
        requirement = type(template).model_validate(data)
        return result.replace(requirements=[requirement])

    with pytest.raises(PipelineError):
        execute(chunks(), stages=[Stage("foreign_source", foreign)])
