"""Synthetic-only extraction checks. No API calls or evaluation answers."""

import copy
import hashlib
import json

import pytest

from optidocu.contracts import Chunk, ChunkSet, DocRef, DocumentMeta, LineSpan
from optidocu.pipeline import PipelineError, Stage, execute, packet_bytes
from optidocu.requirements.extraction import RequirementExtractor


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        return self.response


@pytest.fixture
def source(tmp_path):
    path = 'datasets/automotive-rfq/rfqs/D01/demo.md'
    text = '# 합성 고객 요구\n\n| 요구번호 | 요구 |\n| --- | --- |\n| R01 | 두께 1.00±0.05mm 유지 |\n'
    target = tmp_path / path
    target.parent.mkdir(parents=True)
    target.write_bytes(text.encode('utf-8'))
    doc = DocRef(world_id='SCN-D01', doc_id='REQ-DEMO-REQ', doc_revision='01')
    meta = DocumentMeta(doc=doc, path=path, sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                        media='markdown', available_at='2025-10-01T08:00:00+09:00')
    chunk = Chunk.make(doc, LineSpan(start=5, end=5), kind='table_row',
                       text='요구번호: R01 · 요구: 두께 1.00±0.05mm 유지', table_header=['요구번호', '요구'])
    cs = ChunkSet(dataset_version='synthetic', packet_id='D01-intake', packet_sha256='a' * 64,
                  world_id='SCN-D01', request_id='REQ-DEMO', request_rev='01', stage='intake',
                  as_of='2025-10-01T09:00:00+09:00', documents=[meta], chunks=[chunk])
    proposal = dict(requirement_id='R01', text='두께 1.00±0.05mm를 유지한다.',
                    chunk_id=chunk.chunk_id, line_start=5, line_end=5)
    return tmp_path, cs, proposal


def run(source, payload, **kwargs):
    root, cs, _ = source
    client = FakeClient(payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False))
    extractor = RequirementExtractor(client, root, (cs.documents[0].doc.key,), **kwargs)
    result = execute(cs, stages=[Stage('extraction', extractor)])
    return result, client


def test_pipeline_uses_raw_source_and_preserves_input(source):
    root, cs, proposal = source
    before = cs.model_dump_json()
    result, client = run(source, {'requirements': [proposal]})
    req = result.requirements[0]
    assert req.source.literal == '| R01 | 두께 1.00±0.05mm 유지 |'
    assert req.source.literal != cs.chunks[0].text
    assert req.source.sha256 == cs.documents[0].sha256
    assert req.source.chunk_ids == [cs.chunks[0].chunk_id]
    assert req.owner_function is None and req.support_functions == []
    assert result.evidence == result.drafts == result.checks == []
    assert cs.model_dump_json() == before
    request = client.requests[0]
    assert request.prompt_version == '0.1'
    assert request.response_schema['additionalProperties'] is False
    payload = json.loads(request.user)
    assert payload['chunks'][0]['lines'][0]['text'] == req.source.literal
    assert payload['chunks'][0]['table_header'] == ['요구번호', '요구']


@pytest.mark.parametrize('change', [
    {'chunk_id': 'unknown'}, {'line_start': 4}, {'line_end': 6},
    {'line_start': '5'}, {'requirement_id': 'R02'},
    {'owner_function': 'A-ENG'}, {'source': {'literal': 'invented'}},
])
def test_rejects_fabricated_or_out_of_scope_fields(source, change):
    proposal = {**source[2], **change}
    with pytest.raises(PipelineError):
        run(source, {'requirements': [proposal]})


@pytest.mark.parametrize('response', ['not json', '```json\n{}\n```', '{}', '{"requirements": []}'])
def test_bad_or_empty_response_is_not_success(source, response):
    with pytest.raises(PipelineError):
        run(source, response)


def test_duplicate_requirement_is_rejected(source):
    with pytest.raises(PipelineError):
        run(source, {'requirements': [source[2], copy.deepcopy(source[2])]})


def test_source_tampering_fails_before_call(source):
    root, cs, _ = source
    (root / cs.documents[0].path).write_text('changed', encoding='utf-8')
    client = FakeClient('{}')
    with pytest.raises(PipelineError):
        execute(cs, stages=[Stage('extraction', RequirementExtractor(client, root, (cs.documents[0].doc.key,)))])
    assert not client.requests


def test_budget_fails_before_call(source):
    root, cs, _ = source
    client = FakeClient('{}')
    with pytest.raises(PipelineError):
        execute(cs, stages=[Stage('extraction', RequirementExtractor(client, root, (cs.documents[0].doc.key,), max_input_chars=1))])
    assert not client.requests


@pytest.mark.parametrize('mutation', ['past_world', 'future', 'internal', 'unknown_key'])
def test_selected_input_boundary(source, mutation):
    root, cs, _ = source
    data = cs.model_dump(mode='json')
    if mutation == 'past_world':
        data['world_id'] = 'SCN-D02'
        data['packet_id'] = 'D02-intake'
    elif mutation == 'future':
        data['documents'][0]['available_at'] = '2025-10-02T08:00:00+09:00'
    elif mutation == 'internal':
        data['documents'][0]['path'] = 'datasets/automotive-rfq/histories/D01/intake.md'
    cs = ChunkSet.model_validate(data)
    key = 'unknown' if mutation == 'unknown_key' else cs.documents[0].doc.key
    client = FakeClient('{}')
    with pytest.raises(PipelineError):
        execute(cs, stages=[Stage('extraction', RequirementExtractor(client, root, (key,)))])
    assert not client.requests


def test_rerun_does_not_destroy_existing_result(source):
    root, cs, proposal = source
    result, client = run(source, {'requirements': [proposal]})
    before = packet_bytes(result)
    extractor = RequirementExtractor(client, root, (cs.documents[0].doc.key,))
    with pytest.raises(ValueError, match='empty result'):
        extractor(result, cs)
    assert packet_bytes(result) == before
    assert len(client.requests) == 1


def test_provider_failure_stops_next_stage(source):
    class BrokenClient:
        def complete(self, request):
            raise TimeoutError('synthetic timeout')
    root, cs, _ = source
    later = []
    with pytest.raises(PipelineError) as error:
        execute(cs, stages=[Stage('extraction', RequirementExtractor(BrokenClient(), root, (cs.documents[0].doc.key,))),
                           Stage('next', lambda result, chunks: later.append(True))])
    assert error.value.stage == 'extraction'
    assert not later
