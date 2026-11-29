from pathlib import Path
import sys,itertools,csv
out=Path(__file__).parent
sys.path.insert(0,str(out.parent/'round09-current'))
from shared import pack,load,evaluate,data
prior=out.parent/'round08-validation'
row=load(prior/'row.jsonl');common=load(prior/'common.jsonl');gold=load(data/'gold.jsonl')
old={(r['id'],r['label']):r for r in csv.DictReader((prior/'paired.csv').open())};records=[];assert len(row)==50
for q in sorted(row):
    hs=[h for h in common[q]['hits'] if h['source']=='history'];groups=[list(v) for _,v in itertools.groupby(hs,key=lambda h:h['chunk'])][:3]
    for label,k,dedup in [('base',3,False),('middle',6,False),('candidate',6,True)]:
        hits,n=pack(groups,row[q]['hits'][:k],dedup);facts=evaluate(gold[q],hits)['facts'];v={f['sources'][0]:int(f['found']) for f in facts};assert len(facts)==2 and n<=2400
        r=dict(id=q,case=gold[q]['case'],label=label,hist=v['history'],curr=v['current'],both=min(v.values()),chars=n);records.append(r)
        if label!='middle': assert all(r[key]==int(old[q,label][key]) for key in ['hist','curr','both','chars'])
with (out/'paired.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=records[0]);w.writeheader();w.writerows(records)
for i in range(3):
    rr=records[i::3];print(i,*[sum(r[k] for r in rr) for k in ['hist','curr','both']],sum(r['chars'] for r in rr)/50)
    if i:
        for k in ['hist','curr','both']:
            print(k,[(b['id'][-3:],b[k]-a[k]) for a,b in zip(records[i-1::3],rr) if b[k]!=a[k]])
