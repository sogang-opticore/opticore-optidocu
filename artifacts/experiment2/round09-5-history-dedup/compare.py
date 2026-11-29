from pathlib import Path
import sys,csv,itertools,statistics
from collections import defaultdict
out=Path(__file__).parent
sys.path.insert(0,str(out.parent/'round09-current'))
from shared import pack,load,evaluate,root

def dedup(groups):
    seen=defaultdict(list); result=[]; removed=0
    for group in groups:
        kept=[]
        for h in group:
            key=(h['path'],h['sha256']);a,b=h['start'],h['end'];parts=[(a,b)]
            for x,y in seen[key]:
                parts=[z for l,r in parts for z in [(l,min(r,x)),(max(l,y),r)] if z[0]<z[1]]
            kept.extend(dict(h,start=l,end=r) for l,r in parts)
            removed+=b-a-sum(r-l for l,r in parts);seen[key].append((a,b))
        result.append(kept)
    return result,removed

def replay(split,folder,expected):
    data=root/'evaluation/b-retrieval/v1.2'/split; qs=load(data/'questions.jsonl');gold=load(data/'gold.jsonl'); common=load(folder/'common.jsonl');row=load(folder/'row.jsonl');records=[]
    for q,v in qs.items():
        if v['mode']!='mixed':continue
        history=[h for h in common[q]['hits'] if h['source']=='history'];groups=[list(g) for _,g in itertools.groupby(history,key=lambda h:h['chunk'])][:3];cur=row[q]['hits'][:6];assert len(groups)==3 and len(cur)==6
        new,removed=dedup(groups);rec=dict(id=q,case=v['case'],removed=removed)
        for label,hist in [('old',groups),('new',new)]:
            sent,n=pack(hist,cur,True);fs=evaluate(gold[q],sent)['facts'];ok={f['sources'][0]:int(f['found']) for f in fs};assert len(fs)==2 and n<=2400
            rec.update({label+'_history':ok['history'],label+'_current':ok['current'],label+'_both':min(ok.values()),label+'_chars':n})
        records.append(rec)
    def vals(k):return [r[k] for r in records]
    assert len(records)==50 and tuple(sum(vals('old_'+k)) for k in ['history','current','both','chars'])==expected
    with (out/(split+'.csv')).open('w') as f:
        w=csv.DictWriter(f,fieldnames=records[0]);w.writeheader();w.writerows(records)
    print(split,'overlap questions/sum/mean/max',sum(x>0 for x in vals('removed')),sum(vals('removed')),statistics.mean(vals('removed')),max(vals('removed')))
    for k in ['history','current','both','chars']:
        a,b=vals('old_'+k),vals('new_'+k);print(k,sum(a),sum(b),'up/down',sum(y>x for x,y in zip(a,b)),sum(y<x for x,y in zip(a,b)))
    return sum(vals('new_both'))>expected[2] or sum(vals('new_chars'))<expected[3] or sum(vals('new_current'))>expected[1]
if replay('dev',out.parent/'round01-verified',(21,42,17,119703)):
    replay('validation',out.parent/'round08-validation',(24,42,20,119157))
