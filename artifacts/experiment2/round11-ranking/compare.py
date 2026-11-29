from shared import *
split=sys.argv[1];gold=load(data.parent/split/'gold.jsonl'); prev=load(out.parent/('round09-current' if split=='validation' else 'round01-verified')/'row.jsonl');rows=[]
for line in (out/(split+'.jsonl')).open():
    r=json.loads(line);q=r['id'];hits=r['hits'];label=r['label'];assert gold[q]['mode']=='current'
    if label=='base': assert hits[:16]==prev[q]['hits'][:16]
    sent,n=pack([],hits[:6],True);fs=evaluate(gold[q],sent)['facts'];ok=int(all(x['found'] for x in fs));first=next((k for k in range(1,len(hits)+1) if all(x['found'] for x in evaluate(gold[q],hits[:k])['facts'])),0)
    rows.append(dict(id=q,label=label,ok=ok,first=first,chars=n))
base={r['id']:r for r in rows if r['label']=='base'};assert len(base)==50
with (out/(split+'.csv')).open('w') as f:
    w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
for label in dict.fromkeys(r['label'] for r in rows):
    b=[r for r in rows if r['label']==label]; assert len(b)==50; print(label,sum(r['ok'] for r in b),sum(r['ok']>base[r['id']]['ok'] for r in b),sum(r['ok']<base[r['id']]['ok'] for r in b),[(r['id'][-3:],r['first']) for r in b if not base[r['id']]['ok']])
