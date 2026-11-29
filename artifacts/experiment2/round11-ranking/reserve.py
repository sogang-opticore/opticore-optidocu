from shared import *
gold=load(data.parent/'dev/gold.jsonl');pol={}
for line in (out/'dev.jsonl').open():
    r=json.loads(line);pol[r['id'],r['label']]=r['hits']
key=lambda h:(h['path'],h['start'],h['end'])
rows=[]
for q,label in pol:
    if label!='base':continue
    a=pol[q,label][:6]; orig,n=pack([],a,True);base=int(all(f['found'] for f in evaluate(gold[q],orig)['facts']))
    for alt in ('semantic','word'):
        kept=a[:5]; used={key(h) for h in kept}; extra=next(h for h in pol[q,alt] if key(h) not in used); ev,n=pack([],kept+[extra],True);ok=int(all(f['found'] for f in evaluate(gold[q],ev)['facts'])); rows.append(dict(id=q,alt=alt,base=base,ok=ok,changed=int(key(extra)!=key(a[5]))))
with (out/'reserve.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
for alt in ('semantic','word'):
    b=[r for r in rows if r['alt']==alt];print(alt,sum(r['changed'] for r in b),sum(r['ok'] for r in b),sum(r['ok']>r['base'] for r in b),sum(r['ok']<r['base'] for r in b))
