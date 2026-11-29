from shared import *
base=data.parent/'dev'; gold=load(base/'gold.jsonl'); qs={q for q,v in gold.items() if v['mode']=='current'}; assert len(qs)==50
allrows=[]
for length in (250,400,600):
    ranks=load(out.parent/'round01-verified/row.jsonl' if length==400 else out/(str(length)+'.jsonl'))
    for q in sorted(qs):
        for k in (3,6,8,12,16):
            sent,n=pack([],ranks[q]['hits'][:k],True); fs=evaluate(gold[q],sent)['facts'];allrows.append(dict(id=q,length=length,k=k,ok=int(all(f['found'] for f in fs)),chars=n))
with (out/'dev.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=allrows[0]);w.writeheader();w.writerows(allrows)
ref={r['id']:r['ok'] for r in allrows if r['length']==400 and r['k']==6}
for length in (250,400,600):
    for k in (3,6,8,12,16):
        b=[r for r in allrows if (r['length'],r['k'])==(length,k)];print(length,k,sum(r['ok'] for r in b),round(sum(r['chars'] for r in b)/50),sum(r['ok']>ref[r['id']] for r in b),sum(r['ok']<ref[r['id']] for r in b))
