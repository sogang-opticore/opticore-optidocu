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
import re, hashlib, math
from functools import lru_cache
@lru_cache(None)
def document(path,digest):
    data=(Path('datasets/automotive-rfq')/path).read_bytes()
    assert hashlib.sha256(data).hexdigest()==digest
    return data.decode()
def terms(text):
    words=set(re.findall(r'[a-z0-9]+(?:[-_][a-z0-9]+)*|[가-힣]{2,}',text.lower()))
    ids={w for w in words if any(c.isdigit() for c in w) and any(c.isalpha() for c in w)}
    return words,ids
def select(hits,policy,question):
    if policy=='rank':return hits[:6]
    keep=int(policy[-1]); pool=hits[:16]; words,ids=terms(question); docs=[]
    for h in pool:
        t=document(h['path'],h['sha256'])[h['start']:h['end']]; docs.append(terms(t))
    freq=Counter(w for ws,_ in docs for w in ws)
    def score(i):
        ws,di=docs[i]; ident=len(ids & di)
        lexical=sum(math.log((1+len(pool))/(1+freq[w])) for w in sorted(words & ws))
        return (ident,0 if policy.startswith('id') else lexical)
    i=max(range(keep,len(pool)),key=score)
    order=list(range(len(pool)))
    order.insert(keep,order.pop(i))
    return [pool[j] for j in order[:6]]
def pack(hist,cur):
    left=2400; sent=[]; seen=defaultdict(list)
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
    return sent,2400-left
rows=[]
for q,ref in prior.items():
    hist=[h for h in history[q]['hits'] if h['source']=='history']; groups=[list(g) for _,g in itertools.groupby(hist,key=lambda h:h['chunk'])][:3]
    for policy in ('rank','id3','words3','id5','words5'):
        cur=select(current[q]['hits'],policy,gold[q]['question']); sent,n=pack(groups,cur); fs=evaluate(gold[q],sent)['facts']; ok={f['sources'][0]:int(f['found']) for f in fs}; r=dict(id=q,policy=policy,hist=ok['history'],curr=ok['current'],both=ok['history']*ok['current'],chars=n)
        if policy=='rank': assert all(r[k]==int(ref[k]) for k in ('hist','curr','both','chars'))
        rows.append(r)
assert len(prior)==50
with (out/'paired.csv').open('w') as f:
    writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
for policy in ('rank','id3','words3','id5','words5'):
    batch=[r for r in rows if r['policy']==policy]; print(policy,*[sum(r[k] for r in batch) for k in ('hist','curr','both')],sum(r['chars'] for r in batch)/50)
    for k in ('curr','both'):
        print(k,'gain',[r['id'][-3:] for r in batch if r[k]>int(prior[r['id']][k])],'loss',[r['id'][-3:] for r in batch if r[k]<int(prior[r['id']][k])])
