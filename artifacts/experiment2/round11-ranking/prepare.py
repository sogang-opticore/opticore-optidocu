from pathlib import Path
out=Path(__file__).parent
s=(out.parent/'round09-current/windows.py').read_text().splitlines(); lines=[]
for line in s:
    if line.startswith('dev ='): line="dev=root/'evaluation/b-retrieval/v1.2'/sys.argv[1]"
    if line.startswith('for name,'): line="for name,preserve in [('row',True)]:"
    if line.lstrip().startswith('ranking='): break
    lines.append(line)
indent=line[:len(line)-len(line.lstrip())]
body="""from dataclasses import replace
for label,(d,s,c) in {'base':(1,1,1),'semantic':(1,0,0),'word':(0,1,0),'no_code':(1,1,0),'no_word':(1,0,1),'no_semantic':(0,1,1)}.items():
    cfg=replace(params,dense_weight=d,sparse_weight=s,code_weight=c)
    ranking=_rank(reading.question,pool,vectors,vec,list(reading.codes),cfg,content_terms(reading.question)|set(reading.codes),rare_ratio=1.0)
    hits=[dict(spans[r['index']],chunk=i,rank=i) for i,r in enumerate(ranking,1)]
    predictions.append(dict(id=q['id'],label=label,hits=hits))"""
lines.extend(indent+v for v in body.splitlines());lines.extend(["assert len(predictions)==300","with (out/(sys.argv[1]+'.jsonl')).open('w') as f:","    for row in predictions: print(json.dumps(row),file=f)"])
(out/'rank.py').write_text(chr(10).join(lines))