import json, sys
from pathlib import Path
from statistics import mean
sys.path.insert(0,'experiments/b-retrieval/tools')
from score import evaluate
out=Path(__file__).parent
dev=Path('datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev')
def read(path):
    return {r['id']:r for r in map(json.loads,path.read_text().splitlines())}
golds=read(dev/'gold.jsonl'); common=read(out/'common.jsonl'); assert len(common)==150
rows=[]; details=[]
for name in ('product','common','raw','row'):
    data=read(out/(name+'.jsonl')); assert len(data)==(100 if name in ('raw','row') else 150)
    for mode in ('current','mixed'):
        for cap in (None,2400):
            records=[]
            for id,g in golds.items():
                if g['mode']!=mode: continue
                hits=data[id]['hits']
                if name in ('raw','row'):
                    hits=hits[:6 if mode=='current' else 3]
                    if mode=='mixed':
                        hist=[h for h in common[id]['hits'] if h['source']=='history']; groups=list(dict.fromkeys(h['chunk'] for h in hist)); assert len(groups)==3
                        hits=[h for i in range(3) for h in [*[x for x in hist if x['chunk']==groups[i]],hits[i]]]
                delivered=[]; left=cap
                for h in hits:
                    length=h['end']-h['start']; size=length if left is None else min(length,left)
                    if size: delivered.append(dict(h,end=h['start']+size))
                    if left is not None: left-=size
                curr=[h for h in delivered if h['source']=='current']; result=evaluate(g,curr)
                facts=[f for f in result['facts'] if f['sources']==['current']]; assert facts
                passed=all(f['found'] for f in facts)
                records.append(dict(id=id,case=g['case'],success=passed,found=sum(f['found'] for f in facts),total=len(facts),chars=sum(h['end']-h['start'] for h in curr),hits=curr, refs=result['found_evidence']))
            assert len(records)==50
            for r in records: details.append(dict(method=name,mode=mode,cap=cap,**r))
            rows.append([name,mode,cap,sum(r['success'] for r in records),sum(r['found'] for r in records),sum(r['total'] for r in records),round(mean(r['chars'] for r in records))])
(out/'summary.json').write_text(json.dumps(rows)); (out/'details.jsonl').write_text(''.join(json.dumps(d,ensure_ascii=False)+'\n' for d in details))
print(rows)
for cap in (None,2400):
    d={(r['method'],r['id']):r for r in details if r['cap']==cap}
    for mode in ('current','mixed'):
        ids=[id for id,g in golds.items() if g['mode']==mode]
        win=[i for i in ids if d['row',i]['success'] and not d['raw',i]['success']]; loss=[i for i in ids if d['raw',i]['success'] and not d['row',i]['success']]
        print('PAIR',cap,mode,win,loss)
        if cap is None:
            for i in (win[:1]+loss[:1]):
                print('CASE',i,[(e['path'],e.get('line_start'),e.get('line_end')) for e in golds[i]['evidence'].values() if e['source']=='current'])
