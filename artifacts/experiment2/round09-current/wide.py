from pathlib import Path
import itertools, csv, json, sys
from collections import Counter,defaultdict
sys.path.insert(0,'experiments/b-retrieval/tools')
from score import evaluate
out=Path(__file__).parent
old=out.parent/'round01-verified'
def load(p):
    return {v['id']:v for v in map(json.loads,p.read_text().splitlines())}
def pack(hist,cur,dedup):
    left=100000; sent=[]; seen=defaultdict(list)
    for pair in itertools.zip_longest(hist,[[h] for h in cur],fillvalue=[]):
        for h in itertools.chain.from_iterable(pair):
            a,b=h['start'],h['end']; spans=[(a,b)]
            if dedup and h['source']=='current':
                key=h['path'],h['sha256']
                for x,y in seen[key]:
                    spans=[z for l,r in spans for z in ((l,min(r,x)),(max(l,y),r)) if z[0]<z[1]]
                seen[key].append((a,b))
            for l,r in spans:
                n=min(left,r-l); left-=n
                if n: sent.append(dict(h,start=l,end=l+n))
    return sent,100000-left
import hashlib
from functools import lru_cache
root=Path('datasets/automotive-rfq'); data=root/'evaluation/b-retrieval/v1.2/validation'
