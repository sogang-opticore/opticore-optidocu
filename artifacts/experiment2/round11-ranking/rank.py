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
dev=root/'evaluation/b-retrieval/v1.2'/sys.argv[1]
readlines = lambda p: [json.loads(x) for x in p.read_text().splitlines()]
qs = [q for q in readlines(dev / 'questions.jsonl') if q['mode'] == 'current']
cat = json.loads((dev / 'corpus.json').read_text())
emb = CachedEmbedder(local_embedder(), out / 'raw-vectors.sqlite3')
from optidocu.b_pipeline.settings import merge
params = merge(load_settings(),json.loads((out/'settings.json').read_text())).rfq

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
        nxt = max(start + 1, end - 80)
        if preserve:
            for a, b in rows:
                if a < nxt < b:
                    nxt = a if a > start else b
                    break
        start = nxt if nxt > start else end

for name,preserve in [('row',True)]:
    predictions = []
    for case in sorted({q['case'] for q in qs}):
        pool, spans = [], []
        for path in cat['cases'][case]['current']:
            data = (root/path).read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            assert sha == cat['files'][path]['sha256']
            txt = data.decode()
            for a,b in windows(txt,preserve):
                pool.append(txt[a:b]); spans.append(dict(path=path,sha256=sha,start=a,end=b,source='current'))
        vectors = np.asarray(emb.encode(pool),dtype=np.float32)
        for q in (q for q in qs if q['case']==case):
            dt=datetime.fromisoformat(q['as_of'])
            reading=interpret(q['question'],now=dt,as_of=dt,scope='both' if q['mode']=='mixed' else 'rfq')
            vec,=emb.encode([reading.question],query=True)
            from dataclasses import replace
            for label,(d,s,c) in {'base':(1,1,1),'semantic':(1,0,0),'word':(0,1,0),'no_code':(1,1,0),'no_word':(1,0,1),'no_semantic':(0,1,1)}.items():
                cfg=replace(params,dense_weight=d,sparse_weight=s,code_weight=c)
                ranking=_rank(reading.question,pool,vectors,vec,list(reading.codes),cfg,content_terms(reading.question)|set(reading.codes),rare_ratio=1.0)
                hits=[dict(spans[r['index']],chunk=i,rank=i) for i,r in enumerate(ranking,1)]
                predictions.append(dict(id=q['id'],label=label,hits=hits))
assert len(predictions)==300
with (out/(sys.argv[1]+'.jsonl')).open('w') as f:
    for row in predictions: print(json.dumps(row),file=f)