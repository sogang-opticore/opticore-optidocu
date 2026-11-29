from pathlib import Path
import csv,json,sys,hashlib,statistics,collections,itertools
sys.path.insert(0,'experiments/b-retrieval/tools')
from score import evaluate
out=Path(__file__).parent
old=out.parent/'round01-verified'; root=Path('datasets/automotive-rfq'); dev=root/'evaluation/b-retrieval/v1.2/dev'
def read(p):
    a=[json.loads(s) for s in p.read_text().splitlines()]; d={v['id']:v for v in a}; assert len(a)==len(d);return d
pred={m:read(old/(m+'.jsonl')) for m in ['raw','row','common']}; gs=read(dev/'gold.jsonl'); cat=json.loads((dev/'corpus.json').read_text()); ids={i for i,g in gs.items() if g['mode'] in ('mixed','current')}; assert len(ids)==100 and all(set(pred[m])==ids for m in ['raw','row'])
texts={}
for m in ('raw','row'):
 for i in ids:
    hs=pred[m][i]['hits'];assert [h['rank'] for h in hs]==list(range(1,len(hs)+1))
    for h in hs:
        p=h['path']; assert p in cat['cases'][gs[i]['case']]['current']
        if p not in texts:
            b=(root/p).read_bytes();assert hashlib.sha256(b).hexdigest()==cat['files'][p]['sha256'];texts[p]=b.decode()
        assert h['sha256']==cat['files'][p]['sha256'] and 0<=h['start']<h['end']<=len(texts[p])
def segments(h, seen, dedup):
    a,b=h['start'],h['end']; pieces=[(a,b)];key=(h['path'],h['sha256'],h['source'])
    if dedup:
        for x,y in seen[key]:
            pieces=[z for l,r in pieces for z in ((l,min(x,r)),(max(l,y),r)) if z[0]<z[1]]
    seen[key].append((a,b));return [dict(h,start=l,end=r) for l,r in pieces]
def replay(i,m,k,cap,dedup):
    curr=[[h] for h in pred[m][i]['hits'][:k]]; history=[h for h in pred['common'][i]['hits'] if h['source']=='history'] if gs[i]['mode']=='mixed' else []
    hg=[list(v) for _,v in itertools.groupby(history,key=lambda h:h['chunk'])];order=[h for pair in itertools.zip_longest(hg,curr,fillvalue=[]) for group in pair for h in group]; result=[];left=cap;total=0;seen=collections.defaultdict(list)
    for h in order:
        for s in segments(h,seen,dedup and h['source']=='current'):
            n=min(s['end']-s['start'],left);left-=n;total+=n
            if n and s['source']=='current': result.append(dict(s,end=s['start']+n))
    facts=[f for f in evaluate(gs[i],result)['facts'] if f['sources']==['current']];assert facts
    return dict(id=i,case=gs[i]['case'],mode=gs[i]['mode'],method=m,k=k,cap=cap,dedup=dedup,ok=int(all(f['found'] for f in facts)),strict=int(all(f['strict_found'] for f in facts)),found=sum(f['found'] for f in facts),facts=len(facts),chars=sum(s['end']-s['start'] for s in result),totalchars=total)
rows=[replay(i,m,k,c,d) for i in sorted(ids) for m in ('raw','row') for k in (1,3,6,8,12,16) for c in (1200,2400,4800,1000000) for d in (False,True)]
with (out/'replay.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
def group(mode,m,k,c,d=False):return [r for r in rows if (r['mode'],r['method'],r['k'],r['cap'],r['dedup'])==(mode,m,k,c,d)]
def val(rr):return sum(r['ok'] for r in rr)
for mode in ('current','mixed'):
 for m in ('raw','row'):
    print('CURVE',mode,m,[val(group(mode,m,k,1000000)) for k in (1,3,6,8,12,16)])
 for c in (1200,2400,4800):
    print('CAP',mode,c,[(val(group(mode,'row',k,c)),val(group(mode,'row',k,c,True))) for k in (3,6,12,16)])
base=group('mixed','raw',3,1000000); alt=group('mixed','row',3,1000000);diff=collections.Counter(); assert [r['id'] for r in base]==[r['id'] for r in alt]
for a,b in zip(base,alt):diff[a['case']]+=b['ok']-a['ok']
print('CASEDELTAS',sorted(diff.items()));print('LEAVEOUT',[sum(diff.values())-v for v in diff.values()]);
for m in ('raw','row'):
 i='B-DEV-MIXED-009'; first=next((k for k in range(1,17) if replay(i,m,k,1000000,False)['ok']),None);print('009',m,first)
 for h in pred[m][i]['hits'][:3]:print('TOP',m,h['rank'],h['path'],texts[h['path']][:h['start']].count('\n')+1,texts[h['path']][:h['end']].count('\n')+1)
for mode in ('mixed','current'):
 for k in (3,6,12,16):
    rr=group(mode,'row',k,2400);print('COST',mode,k,val(rr),sum(r['strict'] for r in rr),round(statistics.mean(r['totalchars'] for r in rr)),sum(r['found'] for r in rr),sum(r['facts'] for r in rr))
