from mixed import *
from wide import pack as widepack
for q,c,k,h in sorted(missing):
    if k>6:continue
    hist=[x for x in load(prev/'common.jsonl')[q]['hits'] if x['source']=='history']; groups=[list(g) for _,g in itertools.groupby(hist,key=lambda x:x['chunk'])][:3]; cur=ranks[q]['hits'][:6]; packed,n=pack(groups,cur,True); assert packed==actual[q]['hits']; wide,n=widepack(groups,cur,True); print(q[-3:],success(q,wide),n)
