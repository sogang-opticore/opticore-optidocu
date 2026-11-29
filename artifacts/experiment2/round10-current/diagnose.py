from shared import *
old=out.parent/'round09-current';gold=load(data/'gold.jsonl'); results=list(csv.DictReader((old/'single.csv').open()))
for m in ('raw','row'):
    pred=load(old/(m+'.jsonl'))
    for r in results:
        if r['method']!=m or r['ok']!='0':continue
        q=r['id']; hits=pred[q]['hits']; first=next((k for k in range(1,len(hits)+1) if all(f['found'] for f in evaluate(gold[q],hits[:k])['facts'])),0)
        print(m,q[-3:],first)
