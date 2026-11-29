from pathlib import Path
import itertools, csv, json, sys
from collections import Counter,defaultdict
sys.path.insert(0,'experiments/b-retrieval/tools')
from score import evaluate
out=Path(__file__).parent
old=out.parent/'round01-verified'
def load(p):
    return {v['id']:v for v in map(json.loads,p.read_text().splitlines())}
gold=load(Path('datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev/gold.jsonl'))
history=load(old/'common.jsonl'); current=load(old/'row.jsonl')
prior={r['id']:r for r in csv.DictReader((out.parent/'round02-replay/mixed.csv').open()) if [r[k] for k in ['method','nh','nc','cap','reverse','dedup']]==['row','3','6','2400','0','1']}
def pack(hist,cur,cap):
    left=cap; sent=[]; seen=defaultdict(list)
    for pair in itertools.zip_longest(hist,[[h] for h in cur],fillvalue=[]):
        for h in itertools.chain.from_iterable(pair):
            a,b=h['start'],h['end']; spans=[(a,b)]
            if h['source']=='current':
                key=h['path'],h['sha256']
                for x,y in seen[key]:
                    spans=[z for l,r in spans for z in ((l,min(r,x)),(max(l,y),r)) if z[0]<z[1]]
                seen[key].append((a,b))
            for l,r in spans:
                n=min(left,r-l); left-=n
                if n: sent.append(dict(h,start=l,end=l+n))
    return sent,cap-left
rows=[]
for q,ref in prior.items():
    hist=[h for h in history[q]['hits'] if h['source']=='history']; groups=[list(g) for _,g in itertools.groupby(hist,key=lambda h:h['chunk'])][:3]; cur=current[q]['hits'][:6]
    for cap in (2400,2100,1800):
        sent,n=pack(groups,cur,cap); facts=evaluate(gold[q],sent)['facts']; ok={f['sources'][0]:int(f['found']) for f in facts}; r=dict(id=q,cap=cap,hist=ok['history'],curr=ok['current'],both=ok['history']*ok['current'],chars=n)
        if cap==2400: assert all(r[k]==int(ref[k]) for k in ('hist','curr','both','chars'))
        assert all(r[k]<=int(ref[k]) for k in ('hist','curr','both','chars')); rows.append(r)
assert len(prior)==50
with (out/'paired.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
for cap in (2400,2100,1800):
    b=[r for r in rows if r['cap']==cap]; print(cap,*[sum(r[k] for r in b) for k in ('hist','curr','both')],sum(r['chars'] for r in b)/50)
    for k in ('hist','curr','both'): print(k,'loss',sorted(r['id'][-3:] for r in b if r[k]<int(prior[r['id']][k])))
