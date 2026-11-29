from optidocu.a_pipeline import a4
from optidocu.a_pipeline.revisions import compatible_revision_notes, coordinate_comparisons, drawing_headers


def chunk(key, doc, text, kind='paragraph'):
    return dict(chunk_id=key, document_id=doc, filename=doc, text=text, kind=kind, is_drawing=True)


def row(source, kind, quote):
    return dict(kind=kind, text=quote, citations=[dict(chunk_id=source['chunk_id'], quote=quote)])


def test_only_consistent_revision_descriptions_bypass_conflict():
    note = '기존 도면의 R4 비교표기는 D, 이번 요청 R5은 F와 대응합니다.'
    mapping = chunk('map', 'change', 'PART-4/D → PART-4/F. ' + note)
    header = chunk('head', 'old', '문서번호: PART-4 · 개정: D')
    identity = chunk('id', 'old', '품번 P · 개정 D')
    source = {c['chunk_id']: c for c in (mapping, header, identity)}
    compared = row(mapping, 'source_condition', note)
    def compatible(other):
        return compatible_revision_notes(compared, other, source, drawing_headers(source.values()))
    assert compatible(row(identity, 'drawing_identity', identity['text']))
    assert compatible(row(mapping, 'source_condition', '선행 요청 ABC의 D판과 이번 F판을 구분합니다.'))
    assert not compatible(row(mapping, 'source_condition', '선행 요청 ABC의 F판과 이번 D판을 구분합니다.'))
    assert not compatible(row(identity, 'requirement', '개정 D 기준으로 생산해야 합니다.'))
    header['text'] = '문서번호: ELSE-1 · 개정: D'
    assert not compatible(row(identity, 'drawing_identity', identity['text']))


def test_revision_table_scopes_correction_to_feature_document_and_axis():
    header = chunk('hdr', 'drawing', '문서번호: PART-4 · 개정: F')
    comparison = chunk('table', 'drawing', '특성: P3 · 기존 D x/y: 12 / 43 · F x/y: 12 / 46 · 변경: y+3', 'table_row')
    chunks = [header, comparison]
    tables = coordinate_comparisons(chunks, [header], 'PART-4/F에서 P3 위치 변경')
    assert not coordinate_comparisons(chunks, [header], 'PART-4/F에서 P30 위치 변경')
    assert not coordinate_comparisons(chunks, [header], 'OTHER-4/F에서 P3 위치 변경')
    assert not coordinate_comparisons(chunks, [], 'PART-4/F에서 P3 위치 변경')
    assert not coordinate_comparisons(chunks+[dict(comparison,chunk_id='other')], [header], 'PART-4/F에서 P3 위치 변경')
    claims = [dict(text=t,basis='customer_requirement',citations=[]) for t in
              ('P3의 y 43을 적용', '기존 D판의 P3 y 43', 'P3의 x 12', 'P30의 y 43')]
    gaps = ['P3의 y 43으로 검사합니까?', 'P3의 x 12를 확인해 주세요.']
    sources = {}
    a4._correct_revision_coordinates(claims, gaps, sources, tables)
    assert [c['text'] for c in claims] == ['기존 D판의 P3 y 43','P3의 x 12','P30의 y 43',comparison['text']]
    assert claims[-1]['citations'] == [dict(source_id='table', quote=sources['table']['text'])]
    assert '43' not in gaps[0] and '개정 F' in gaps[0]
    assert gaps[1] == 'P3의 x 12를 확인해 주세요.'


def test_old_pair_in_question_after_move_has_no_axis_labels():
    from optidocu.a_pipeline.revisions import stale_coordinate
    def stale(text):
        return stale_coordinate(text, 'P3', 'D', ('12', '43'), ('12', '46'))
    assert stale('P3 이동 후 검사 기준(전개 좌표 12 / 43)이 맞습니까?')
    assert not stale('P3의 기존 전개 좌표 12 / 43에서 이번 좌표 12 / 46으로 바뀝니까?')
    assert not stale('P3의 전개 좌표 99 / 43은 어느 개정입니까?')
