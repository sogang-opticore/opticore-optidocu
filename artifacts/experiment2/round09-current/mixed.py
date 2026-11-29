from shared import *
prev=out.parent/'round08-validation'
gold=load(data/'gold.jsonl'); ranks=load(prev/'row.jsonl'); pairs=list(csv.DictReader((prev/'paired.csv').open())); actual={v['id']:v for line in (prev/'inputs.jsonl').open() if (v:=json.loads(line))['label']=='candidate'}
def success(q,h):
    fs=[f for f in evaluate(gold[q],h)['facts'] if f['sources']==['current']]; assert len(fs)==1;return int(fs[0]['found'])
missing=[]
for r in pairs:
    if r['label']!='candidate':continue
    q=r['id']; delivered=success(q,actual[q]['hits']); assert delivered==int(r['curr'])
    if delivered:continue
    hits=ranks[q]['hits']; assert len(hits)==16
    first=next((k for k in range(1,17) if success(q,hits[:k])),0); missing.append((q,r['case'],first,int(r['hist'])))
assert len(missing)==8
with (out/'mixed_misses.csv').open('w') as f:
    w=csv.writer(f);w.writerow(['id','case','first_complete_rank_zero_if_absent','history_delivered']);w.writerows(sorted(missing))
for q,c,k,h in sorted(missing):print(q[-3:],c,k,h)
