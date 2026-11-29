from shared import *
qs={q:r for q,r in load(data/'questions.jsonl').items() if r['mode']=='current'}; assert len(qs)==50
rows=[]; gold=load(data/'gold.jsonl')
for method in ['raw','row']:
    ranks=load(out/(method+'.jsonl')); assert set(ranks)==set(qs)
    for q in sorted(qs):
        hits=ranks[q]['hits'][:6];assert len(hits)==6
        sent,n=pack([],hits,True);fs=evaluate(gold[q],sent)['facts'];assert fs and all(f['sources']==['current'] for f in fs)
        rows.append(dict(id=q,case=qs[q]['case'],method=method,ok=int(all(f['found'] for f in fs)),facts=sum(f['found'] for f in fs),total=len(fs),chars=n))
    b=rows[-50:];print(method,*[sum(r[k] for r in b) for k in ('ok','facts','total')],sum(r['chars'] for r in b)/50)
with (out/'single.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
for a,b in zip(rows[:50],rows[50:]):
    assert a['id']==b['id']
    if not(a['ok'] and b['ok']): print(a['id'],a['case'],a['ok'],b['ok'])
