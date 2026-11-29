import compare as c
import csv
with (c.out/'selection.csv').open('w') as f:
    w=csv.writer(f);w.writerow(['question','policy','selected_ranks','changed','introduced_below_6'])
    for policy in ('id3','words3','id5','words5'):
        changed=deep=0
        for q in c.prior:
            pool=c.current[q]['hits']; picked=c.select(pool,policy,c.gold[q]['question']); ranks=[pool.index(h)+1 for h in picked]; x=ranks!=list(range(1,7)); y=max(ranks)>6;changed+=x;deep+=y;w.writerow([q,policy,ranks,int(x),int(y)])
        print(policy,changed,deep)
