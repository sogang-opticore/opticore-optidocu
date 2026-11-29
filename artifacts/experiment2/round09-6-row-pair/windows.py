"""Paired raw Markdown windows. Run from the worktree root, development split only."""
import hashlib, json, re, sys
from datetime import datetime
from pathlib import Path
import numpy as np
sys.path.insert(0, 'experiments/b-retrieval/tools')
from product_hits import CachedEmbedder
from optidocu.a_pipeline.retrieval import local_embedder
from optidocu.b_pipeline.retrievers import _rank
from optidocu.b_pipeline.interpret import interpret, content_terms
from optidocu.b_pipeline.settings import load_settings

out = Path(__file__).parent
root = Path('datasets/automotive-rfq')
dev = root / 'evaluation/b-retrieval/v1.2/dev'
readlines = lambda p: [json.loads(x) for x in p.read_text().splitlines()]
qs=[dict(q,question='이번 긴급 추가물량의 견적 수량과 실제 확정주문 수량은 각각 얼마야?') for q in readlines(dev/'questions.jsonl') if q['id']=='B-DEV-CURRENT-027']
cat = json.loads((dev / 'corpus.json').read_text())
emb = CachedEmbedder(local_embedder(), out / 'raw-vectors.sqlite3')
from optidocu.b_pipeline.settings import merge
params = merge(load_settings(), json.loads((out.parent/'round10-current/settings.json').read_text())).rfq

def windows(text, preserve):
    rows = [(m.start(), m.end()) for m in re.finditer(r'(?m)^[ \t]*\|[^\n]+', text)]
    start = 0
    while start < len(text):
        end = min(start + 400, len(text))
        if preserve:
            for a, b in rows:
                if a < end < b:
                    end = a if a > start else b
                    break
        yield start, end
        if end == len(text): break
        nxt = max(start + 1, end - overlap)
        if preserve:
            for a, b in rows:
                if a < nxt < b:
                    nxt = a if a > start else b
                    break
        start = nxt if nxt > start else end

from itertools import product
for layout,preserve in product(('original','two_rows'),(False,True)):
    overlap=80
    name=layout+('-row' if preserve else '-raw'); stats={}
    predictions = []
    for case in sorted({q['case'] for q in qs}):
        pool, spans = [], []
        for path in cat['cases'][case]['current']:
            data = (root/path).read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            assert sha == cat['files'][path]['sha256']
            txt = data.decode()
            if path=='rfqs/D05/quantity-schedule.md':
                a='추가견적총량2,000개'; b='확정주문0'; c='기존주문2,000개를 포함한 총4,000개 신규발주라는 뜻이 아닙니다.'
                old=a+', '+b+'. '+c
                assert txt.count(old)==1
                if layout=='two_rows': txt=txt.replace(old,'\n\n| 항목 | 내용 |\n|---|---|\n| 수량 | '+a+' |\n| 주문 상태 | '+b+'. '+c+' |\n\n')
                sha=hashlib.sha256(txt.encode()).hexdigest();(out/(layout+'.md')).write_text(txt)
            pairs=list(windows(txt,preserve)); stats[path]=[max(0,left[1]-right[0]) for left,right in zip(pairs,pairs[1:])]
            for a,b in pairs:
                pool.append(txt[a:b]); spans.append(dict(path=path,sha256=sha,start=a,end=b,source='current'))
        vectors = np.asarray(emb.encode(pool),dtype=np.float32)
        for q in (q for q in qs if q['case']==case):
            dt=datetime.fromisoformat(q['as_of'])
            reading=interpret(q['question'],now=dt,as_of=dt,scope='both' if q['mode']=='mixed' else 'rfq')
            vec,=emb.encode([reading.question],query=True)
            ranking=_rank(reading.question,pool,vectors,vec,list(reading.codes),params,content_terms(reading.question)|set(reading.codes),rare_ratio=1.0)
            hits=[dict(spans[r['index']],chunk=i,rank=i) for i,r in enumerate(ranking[:16],1)]
            predictions.append(dict(id=q['id'],hits=hits))
    assert len(predictions)==1
    (out/(name+'.jsonl')).write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in predictions))
    (out/(name+'-geometry.json')).write_text(json.dumps(stats))
