from shared import *
prior={r['id']:r for r in csv.DictReader((out.parent/'round09-current/single.csv').open()) if r['method']=='row'}; gold=load(data/'gold.jsonl');ranks=load(out/'followup/250.jsonl');assert len(prior)==50 and prior.keys()==ranks.keys();rows=[]
for k in (8,12):
    gain=[];loss=[]; lengths=[];facts=0
    for q,r in sorted(prior.items()):
        sent,n=pack([],ranks[q]['hits'][:k],True);fs=evaluate(gold[q],sent)['facts']; ok=int(all(f['found'] for f in fs));facts+=sum(f['found'] for f in fs);lengths.append(n);old=int(r['ok']);rows.append(dict(id=q,k=k,ok=ok,base=old,chars=n));
        if ok>old:gain.append(q[-3:])
        if ok<old:loss.append(q[-3:])
    print(k,47+len(gain)-len(loss),facts,sum(lengths)/50,'gain',gain,'loss',loss)
with (out/'followup/paired.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
