import csv, json, sys
from pathlib import Path
from collections import Counter
sys.path.insert(0,'experiments/b-retrieval/tools')
from score import evaluate
out=Path(__file__).parent
old=out.parent/'round01-verified'
def load(p):
    return {v['id']:v for v in map(json.loads,p.read_text().splitlines())}
gold=load(Path('datasets/automotive-rfq/evaluation/b-retrieval/v1.2/dev/gold.jsonl'))
common=load(old/'common.jsonl'); current=load(old/'row.jsonl')
rows=[]
for r in csv.DictReader((out.parent/'round02-replay/mixed.csv').open()):
    if tuple(r[k] for k in ('method','nh','nc','cap','reverse','dedup'))!=('row','3','6','2400','0','1'): continue
    q=r['id']; g=gold[q]; hist=[h for h in common[q]['hits'] if h['source']=='history']; assert len(set(h['chunk'] for h in hist))==3
    row={'id':q,'case':g['case']}
    for src,hits,field in [('history',hist,'hist'),('current',current[q]['hits'][:6],'curr')]:
        def classify(hits):
            facts=[f for f in evaluate(g,hits)['facts'] if f['sources']==[src]]
            assert len(facts)==1
            return int(facts[0]['found'])
        full=classify(hits); packed=int(r[field]); assert full>=packed
        paths={h['path'] for h in hits}; evidence={v['path'] for v in g['evidence'].values() if v['source']==src}
        row[src]=('delivered' if packed else 'packing_loss' if full else 'some_gold_file' if paths & evidence else 'no_gold_file')
        row[src+'_full']=full
    rows.append(row)
assert len({r['id'] for r in rows})==len(rows)==50
with (out/'diagnosis.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
for src in ['history','current']: print(src,dict(Counter(r[src] for r in rows)))
print('both_uncapped',sum(r['history_full']*r['current_full'] for r in rows))
