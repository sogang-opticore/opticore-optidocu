from diagnose import rows, gold, current, evaluate, out
import csv
with (out/'deeper.csv').open('w') as f:
    w=csv.writer(f);w.writerow(['id','first_complete_rank','history'])
    for r in rows:
        if r['current_full']: continue
        q=r['id']; hits=current[q]['hits']; rank=next(k for k in range(7,len(hits)+1) if any(v['found'] and v['sources']==['current'] for v in evaluate(gold[q],hits[:k])['facts']))
        w.writerow([q,rank,r['history']])
