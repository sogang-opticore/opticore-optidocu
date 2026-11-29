from pathlib import Path
import csv, itertools, json, re, sys
from collections import defaultdict
sys.path.insert(0,'experiments/b-retrieval/tools')
from score import evaluate
root=Path('artifacts/experiment2')
out=Path(__file__).parent
def load(path):
    return {r['id']:r for r in map(json.loads,path.read_text().splitlines())}
def clip(group, limit):
    result=[]
    for h in group:
        size=min(h['end']-h['start'],limit)
        if size>0:
            result.append(dict(h,end=h['start']+size))
            limit-=size
    return result
def pack(groups,cur,limit):
    remaining=2400
    seen=defaultdict(list)
    result=[]
    for hist,h in itertools.zip_longest(groups,cur):
        clipped=clip(hist or [],limit)
        if h:
            key=(h['path'],h['sha256'])
            pieces=[(h['start'],h['end'])]
            for a,b in seen[key]:
                pieces=[part for l,r in pieces for part in [(l,min(r,a)),(max(b,l),r)] if part[0]<part[1]]
            seen[key].append((h['start'],h['end']))
            clipped += [dict(h,start=l,end=r) for l,r in pieces]
        delivered=clip(clipped,remaining)
        remaining-=sum(x['end']-x['start'] for x in delivered)
        result.extend(delivered)
    return result,2400-remaining
for split,folder,expected in [('dev','round01-verified',(21,42,17)),('validation','round08-validation',(24,42,20))]:
    data=Path('datasets/automotive-rfq/evaluation/b-retrieval/v1.2')/split
    qs=load(data/'questions.jsonl'); gold=load(data/'gold.jsonl')
    row=load(root/folder/'row.jsonl'); common=load(root/folder/'common.jsonl')
    rows=[]
    for q in qs:
        if qs[q]['mode']!='mixed': continue
        hist=[h for h in common[q]['hits'] if h['source']=='history']
        groups=[list(g) for k,g in itertools.groupby(hist,key=lambda h:h['chunk'])][:3]
        for limit in [99999,300,225]:
            hits,n=pack(groups,row[q]['hits'][:6],limit)
            facts=evaluate(gold[q],hits)['facts']; ok={f['sources'][0]:int(f['found']) for f in facts}
            rows.append((q,limit,ok['history'],ok['current'],min(ok.values()),n))
    base={r[0]:r for r in rows if r[1]==99999}; assert len(base)==50 and tuple(sum(r[i] for r in base.values()) for i in [2,3,4])==expected
    for cap in [99999,300,225]:
        selected=[r for r in rows if r[1]==cap]
        print(split,cap,*[sum(r[i] for r in selected) for i in [2,3,4]],sum(r[5] for r in selected)/50,'gain/loss',sum(r[4]>base[r[0]][4] for r in selected),sum(r[4]<base[r[0]][4] for r in selected))
    with (out/(split+'-pack.csv')).open('w') as f:
        w=csv.writer(f);w.writerow(['id','history_chunk_cap','history','current','both','chars']);w.writerows(rows)
    pred=defaultdict(dict)
    for r in csv.DictReader((root/'round11-ranking'/(split+'.csv')).open()): pred[r['id']][r['label']]=r
    scores=[]
    for q,methods in pred.items():
        question=qs[q]['question']; label='base' if re.search(r'[0-9]',question) else 'semantic'
        scores.append((q,label,int(methods['base']['ok']),int(methods[label]['ok']),int(methods[label]['chars'])))
    assert len(scores)==50
    print(split,'route',sum(r[1]=='semantic' for r in scores),sum(r[2] for r in scores),sum(r[3] for r in scores),'gain/loss',sum(r[3]>r[2] for r in scores),sum(r[3]<r[2] for r in scores))
    with (out/(split+'-route.csv')).open('w') as f:
        w=csv.writer(f);w.writerow(['id','label','base','chosen','chars']);w.writerows(scores)
