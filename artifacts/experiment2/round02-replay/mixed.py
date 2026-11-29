from pathlib import Path
import json,sys,collections,itertools,statistics,csv
sys.path.insert(0,'experiments/b-retrieval/tools'); from score import evaluate
out=Path(__file__).parent;old=out.parent/'round01-verified';dev=Path('datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev')
def read(p): return {r['id']:r for r in map(json.loads,p.read_text().splitlines())}
gold=read(dev/'gold.jsonl');common=read(old/'common.jsonl');ranks={m:read(old/(m+'.jsonl')) for m in ('raw','row')};results=[]
for (method,data),(nh,nc),cap,reverse,dedup in itertools.product(ranks.items(),[(3,3),(2,4),(1,5),(3,6),(3,12)],[1200,2400,4800],[False,True],[False,True]):
 for id,g in gold.items():
    if g['mode']!='mixed':continue
    hh=[h for h in common[id]['hits'] if h['source']=='history'];hist=[list(v) for _,v in itertools.groupby(hh,key=lambda h:h['chunk'])][:nh];curr=[[h] for h in data[id]['hits'][:nc]]; assert len(hist)==nh
    seq=itertools.zip_longest(*([curr,hist] if reverse else [hist,curr]),fillvalue=[]); seen=collections.defaultdict(list);left=cap;hits=[]
    for pair in seq:
        for h in [h for grp in pair for h in grp]:
            a,b=h['start'],h['end']; pieces=[(a,b)]; key=(h['source'],h['path'],h['sha256'])
            if dedup and h['source']=='current':
                for x,y in seen[key]: pieces=[z for l,r in pieces for z in ((l,min(r,x)),(max(l,y),r)) if z[0]<z[1]]
            seen[key].append((a,b))
            for l,r in pieces:
                n=min(r-l,left);left-=n
                if n:hits.append(dict(h,start=l,end=l+n))
    facts=evaluate(g,hits)['facts']; h_ok,c_ok=[all(f['found'] for f in facts if f['sources']==[src]) for src in ['history','current']];assert sorted(f['sources'] for f in facts)==[['current'],['history']]
    results.append(dict(method=method,nh=nh,nc=nc,cap=cap,reverse=int(reverse),dedup=int(dedup),id=id,case=g['case'],hist=int(h_ok),curr=int(c_ok),both=int(h_ok and c_ok),chars=cap-left))
def pick(m,h,c,cap=2400,rev=0,d=0):return [r for r in results if (r['method'],r['nh'],r['nc'],r['cap'],r['reverse'],r['dedup'])==(m,h,c,cap,rev,d)]
def show(rr):return tuple(sum(r[k] for r in rr) for k in ('hist','curr','both'))+(round(statistics.mean(r['chars'] for r in rr)),)
for m in ranks:
 for h,c in [(3,3),(2,4),(1,5),(3,6),(3,12)]: print('SIX',m,h,c,show(pick(m,h,c)))
for cap in (1200,2400,4800):
 for reverse in (0,1):
    for d in (0,1): print('ORDER',cap,reverse,d,show(pick('row',3,6,cap,reverse,d)))
for label,a,b in [('CURRENT_EXTRA',pick('row',3,3),pick('row',3,6)),('DEDUP',pick('row',3,6),pick('row',3,6,d=1)),('ORDER',pick('row',3,6,d=1),pick('row',3,6,rev=1,d=1))]:
    assert [x['id'] for x in a]==[x['id'] for x in b]; print(label,'wins',[y['id'] for x,y in zip(a,b) if y['both']>x['both']],'loss',[x['id'] for x,y in zip(a,b) if x['both']>y['both']])
with (out/'mixed.csv').open('w') as f:
 w=csv.DictWriter(f,fieldnames=results[0]);w.writeheader();w.writerows(results)
