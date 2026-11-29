from pathlib import Path
import sys,itertools,csv
out=Path(__file__).parent;sys.path.insert(0,str(out.parent.parent/'round09-current'))
from shared import load,pack,evaluate,root
old=out.parent.parent/'round08-validation';gold=load(root/'evaluation/b-retrieval/v1.2/validation/gold.jsonl');common=load(old/'common.jsonl');rows=[]
for p in sorted(out.glob('*.jsonl')):
 length,percent,rrf=map(int,p.stem.split('-'));pred=load(p);assert len(pred)==100
 if p.stem=='400-20-60':assert pred==load(old/'row.jsonl')
 for k in [3,6,12,16]:
  for mode in ['current','mixed']:
   ok=both=chars=count=before=0
   for q,r in pred.items():
    g=gold[q]
    if g['mode']!=mode:continue
    count+=1;cur=r['hits'][:k];hist=[h for h in common.get(q,{}).get('hits',[]) if h['source']=='history'];groups=[list(v) for _,v in itertools.groupby(hist,key=lambda h:h['chunk'])][:3] if mode=='mixed' else [];sent,n=pack(groups,cur,True);fs=evaluate(g,sent)['facts'];raw=evaluate(g,cur)['facts'];before+=all(f['found'] for f in raw if 'current' in f['sources']);ok+=all(f['found'] for f in fs if 'current' in f['sources']);both+=all(f['found'] for f in fs);chars+=n
   assert count==50;rows.append([length,percent,rrf,k,mode,before,ok,both,chars/50])
assert len(rows)==16
with (out/'grid.csv').open('w') as f:
 w=csv.writer(f);w.writerow('length overlap_percent rrf current_k mode before_budget current_complete all_complete avg_chars'.split());w.writerows(rows)
for mode in ['current','mixed']:
 a=[r for r in rows if r[4]==mode];print(mode,'best',max(r[6] for r in a),'top',sorted(a,key=lambda r:(-r[6],r[-1]))[:2])
