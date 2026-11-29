from pathlib import Path
import itertools, csv, json, sys
from collections import Counter,defaultdict
sys.path.insert(0,'experiments/b-retrieval/tools')
from score import evaluate
out=Path(__file__).parent
old=out.parent/'round01-verified'
def load(p):
    return {v['id']:v for v in map(json.loads,p.read_text().splitlines())}
def pack(hist,cur,dedup):
    left=2400; sent=[]; seen=defaultdict(list)
    for pair in itertools.zip_longest(hist,[[h] for h in cur],fillvalue=[]):
        for h in itertools.chain.from_iterable(pair):
            a,b=h['start'],h['end']; spans=[(a,b)]
            if dedup and h['source']=='current':
                key=h['path'],h['sha256']
                for x,y in seen[key]:
                    spans=[z for l,r in spans for z in ((l,min(r,x)),(max(l,y),r)) if z[0]<z[1]]
                seen[key].append((a,b))
            for l,r in spans:
                n=min(left,r-l); left-=n
                if n: sent.append(dict(h,start=l,end=l+n))
    return sent,2400-left
import hashlib
from functools import lru_cache
root=Path('datasets/automotive-rfq'); data=root/'evaluation/b-retrieval/v1.2/validation'
row=load(out/'row.jsonl'); common=load(out/'common.jsonl'); qs={q:r for q,r in load(data/'questions.jsonl').items() if r['mode']=='mixed'}
assert set(qs)==set(row) and len(qs)==50 and set(qs)<=set(common)
meta=json.loads((out/'common.meta.json').read_text()); oldmeta=json.loads((out.parent/'round01-verified/common.meta.json').read_text()); assert all(meta[k]==oldmeta[k] for k in ('settings','embedding','budget','rfq_codes_in_mixed'))
@lru_cache(None)
def source(path,sha):
    b=(root/path).read_bytes(); assert hashlib.sha256(b).hexdigest()==sha; return b.decode()
prepared=[]
for q,r in qs.items():
    cur=row[q]['hits']; hist=[h for h in common[q]['hits'] if h['source']=='history']; groups=[list(g) for _,g in itertools.groupby(hist,key=lambda h:h['chunk'])][:3]; assert len(groups)==3 and len(cur)>=6
    for h in cur[:6]+list(itertools.chain.from_iterable(groups)): assert 0<=h['start']<h['end']<=len(source(h['path'],h['sha256']))
    for label,k,d in [('base',3,False),('candidate',6,True)]:
        hits,n=pack(groups,cur[:k],d); prepared.append(dict(id=q,case=r['case'],label=label,hits=hits,chars=n))
with (out/'inputs.jsonl').open('w') as f:
    for r in prepared: print(json.dumps(r),file=f)
gold=load(data/'gold.jsonl'); rows=[]
for r in prepared:
    facts=evaluate(gold[r['id']],r['hits'])['facts']; ok={f['sources'][0]:int(f['found']) for f in facts};assert len(facts)==2 and set(ok)=={'history','current'}
    rows.append(dict(id=r['id'],case=r['case'],label=r['label'],hist=ok['history'],curr=ok['current'],both=ok['history']*ok['current'],chars=r['chars']))
with (out/'paired.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
for label in ('base','candidate'):
    group=[r for r in rows if r['label']==label]; print(label,*[sum(r[k] for r in group) for k in ('hist','curr','both')],sum(r['chars'] for r in group)/50)
for case in sorted({r['case'] for r in rows}):
    rr=[r for r in rows if r['case']==case]; print(case,len(rr)//2,sum(r['both'] for r in rr[::2]),sum(r['both'] for r in rr[1::2]))
for k in ('curr','both'):
    for delta in (1,-1): print(k,delta,[b['id'] for a,b in zip(rows[::2],rows[1::2]) if b[k]-a[k]==delta])
