from pathlib import Path
import json,csv,collections
out=Path(__file__).parent
questions=Path('datasets/automotive-rfq/evaluation/b-retrieval/v1.2/validation/questions.jsonl')
ids={r['id'] for line in questions.open() if (r:=json.loads(line)).get('mode')=='mixed'}
print('validation mixed',len(ids)); assert ids
for path in Path('artifacts').rglob('*.jsonl'):
    keys=set()
    with path.open() as f:
        for line in f:
            item=json.loads(line)
            if 'hits' in item: keys.add(item.get('id'))
    if keys: print(path.name,len(keys & ids),'/',len(ids))
rows=list(csv.DictReader((out.parent/'round02-replay/mixed.csv').open()))
def pick(n,d):
    return {r['id']:r for r in rows if tuple(r[k] for k in ('method','nh','nc','cap','reverse','dedup'))==('row','3',str(n),'2400','0',str(d))}
a,b=pick(3,0),pick(6,1);assert len(a)==50 and a.keys()==b.keys()
with (out/'dev_by_case.csv').open('w') as f:
    w=csv.writer(f); w.writerow(['case','questions','both_base','both_candidate','gain','loss'])
    for case in sorted({r['case'] for r in a.values()}):
        qs=[q for q in a if a[q]['case']==case]; x=sum(int(a[q]['both']) for q in qs); y=sum(int(b[q]['both']) for q in qs); plus=sum(b[q]['both']>a[q]['both'] for q in qs); minus=sum(b[q]['both']<a[q]['both'] for q in qs);w.writerow([case,len(qs),x,y,plus,minus])
