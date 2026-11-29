from pathlib import Path
import sys,json,hashlib
p=Path('artifacts/experiment2/round09-6-row-pair');sys.path.insert(0,str(p.parent/'round09-current'));from shared import pack
for r in sorted(p.glob('*.jsonl')):
 txt=(p/(r.stem.split('-')[0]+'.md')).read_text();h=json.loads(r.read_text())['hits'][:6];sent,n=pack([],h,True);res=[]
 for clue in ['추가견적총량2,000개','확정주문0. 기존주문2,000개를 포함한 총4,000개 신규발주라는 뜻이 아닙니다.']:
  i=txt.index(clue);need=set(range(i,i+len(clue)));seen=set();rank=None
  for x in sent:
   if x['path']=='rfqs/D05/quantity-schedule.md' and x['sha256']==hashlib.sha256(txt.encode()).hexdigest():seen.update(range(x['start'],x['end']))
   if need<=seen:rank=x['rank'];break
  res.append(rank)
 print(r.stem,res,n)
