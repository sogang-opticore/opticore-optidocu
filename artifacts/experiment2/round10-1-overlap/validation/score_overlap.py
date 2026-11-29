from pathlib import Path
import sys,json,csv,itertools,statistics
out=Path(__file__).parent;sys.path.insert(0,str(out.parent.parent/'round09-current'))
from shared import pack,load,evaluate,root
old=out.parent.parent/'round08-validation';dev=root/'evaluation/b-retrieval/v1.2/validation';gold=load(dev/'gold.jsonl');common=load(old/'common.jsonl');baseline=load(old/'row.jsonl');baseline.update(load(out.parent.parent/'round09-current/row.jsonl'));assert load(out/'80.jsonl')==baseline
rows=[]
for n in (0,80):
 geom=json.loads((out/f'{n}-geometry.json').read_text());v=list(itertools.chain.from_iterable(geom.values()));print('geometry',n,len(geom),len(v)+len(geom),round(statistics.mean(v),1),min(v),max(v))
 for q,r in load(out/f'{n}.jsonl').items():
    g=gold[q];mix=g['mode']=='mixed';h=[x for x in common.get(q,{}).get('hits',[]) if x['source']=='history'];groups=[list(v) for _,v in itertools.groupby(h,key=lambda x:x['chunk'])][:3] if mix else [];hits=r['hits'][:6];sent,size=pack(groups,hits,True);fs=evaluate(g,sent)['facts'];ok=[x['found'] for x in fs if 'current' in x['sources']];rows.append(dict(id=q,mode=g['mode'],overlap=n,case=g['case'],curr=int(all(ok)),all=int(all(x['found'] for x in fs)),chars=size))
with (out/'paired.csv').open('w') as f:
 w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
for mode in ('current','mixed'):
 pair=[]
 for n in (0,80):
    rr=sorted((r for r in rows if r['overlap']==n and r['mode']==mode),key=lambda r:r['id']);assert len(rr)==50;pair.append(rr);print(mode,n,sum(r['curr'] for r in rr),sum(r['all'] for r in rr),round(statistics.mean(r['chars'] for r in rr),2))
 for k in ('curr','all'):
    print(mode,k,[(x['id'][-3:],y[k]-x[k]) for x,y in zip(*pair) if x[k]!=y[k]])
