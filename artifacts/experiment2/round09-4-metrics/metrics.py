from pathlib import Path
import sys,csv,math,time,statistics,re
from functools import lru_cache
from tokenizers import Tokenizer
base=Path('artifacts/experiment2');sys.path.insert(0,str(base/'round09-current'))
from shared import pack,load,evaluate,root,data,itertools,hashlib,json
out=Path(__file__).parent
tok=Tokenizer.from_file('../models/multilingual-e5-small/tokenizer.json');tok.no_truncation();tok.no_padding()
@lru_cache(None)
def doc(path,sha):
 b=(root/path).read_bytes();assert hashlib.sha256(b).hexdigest()==sha;return b.decode()
def types(g):
 ev=g['evidence']; facts=[f for f in g['required_evidence']['all_of'] if all(ev[i]['source']=='current' for a in f['any_of'] for i in a['all_of'])];assert facts
 counts=[];adj=[]
 for combo in itertools.product(*(f['any_of'] for f in facts)):
  rows=set(); separators=set()
  for a in combo:
   for k in a['all_of']:
    e=ev[k];p=e['path'];lines=doc(p,e['sha256']).splitlines()
    for i in range(e['line_start'],e['line_end']+1):
     if lines[i-1].strip().startswith('|') and not re.fullmatch(r'[ \t|:-]+',lines[i-1]):rows.add((p,i))
     if i<len(lines) and re.fullmatch(r'[ \t|:-]+',lines[i]) and '|' in lines[i]:separators.add((p,i+1))
  counts.append(len(rows));adj.append(any((p,i+1) in rows or ((p,i+1) in separators and (p,i+2) in rows) for p,i in rows))
 n=min(counts);return ('multi' if n>=2 else 'one' if n else 'alt' if max(counts) else 'body'),all(adj)
r=[]
for mode,first,second in [('current','raw','row'),('mixed','base','candidate')]:
 qs={k:v for k,v in load(data/'gold.jsonl').items() if v['mode']==mode};assert len(qs)==50
 for label in [first,second]:
  folder=base/('round09-current' if mode=='current' else 'round08-validation');ranks=load(folder/((label if mode=='current' else 'row')+'.jsonl'));hist=load(folder/'common.jsonl') if mode=='mixed' else {}
  for q,g in sorted(qs.items()):
   cat,adj=types(g);hs=[list(v) for _,v in itertools.groupby([h for h in hist.get(q,{}).get('hits',[]) if h['source']=='history'],key=lambda h:h['chunk'])][:3];cur=ranks[q]['hits'][:3 if label=='base' else 6];args=(hs,cur,label!='base');sent,n=pack(*args);times=[]
   for _ in range(20):
    start=time.perf_counter_ns();pack(*args);times.append(time.perf_counter_ns()-start)
   def score(hits):return [int(f['found']) for f in evaluate(g,hits)['facts'] if 'current' in f['sources']]
   fs=score(sent);before=score(cur);assert fs and len(fs)==len(before)
   nt=sum(len(tok.encode(doc(h['path'],h['sha256'])[h['start']:h['end']],add_special_tokens=False).ids) for h in sent)
   r.append(dict(mode=mode,label=label,id=q,case=g['case'],cat=cat,adj=adj,before=min(before),ok=min(fs),found=sum(fs),total=len(fs),frac=sum(fs)/len(fs),chars=n,tokens=nt,us=statistics.median(times)/1000))
  z=[v for v in r if v['mode']==mode and v['label']==label];print(mode,label,'pre/post',sum(v['before'] for v in z),sum(v['ok'] for v in z),'partial/char/tok',*[round(statistics.mean(v[k] for v in z),2) for k in ['frac','chars','tokens']],'partial%',round(100*statistics.mean(v['frac'] for v in z),2),'p95us',round(sorted(v['us'] for v in z)[47],1));print('groups',[(c,sum(v['ok'] for v in z if (v['adj'] if c=='adj' else v['cat']==c)),sum(1 for v in z if (v['adj'] if c=='adj' else v['cat']==c))) for c in ['body','alt','one','multi','adj']]);print('multiIDs',[(v['id'][-3:],v['ok']) for v in z if v['cat']=='multi'])
 a,b=[[v for v in r if v['mode']==mode and v['label']==l] for l in [first,second]];print('changes',[(x['case'],x['id'][-3:],y['ok']-x['ok']) for x,y in zip(a,b) if x['ok']!=y['ok']]);print('classcheck',[(v['id'][-3:],qs[v['id']]['question']) for v in b if v['cat']=='multi'])
with (out/'metrics.csv').open('w') as f:
 w=csv.DictWriter(f,fieldnames=r[0]);w.writeheader();w.writerows(r)
