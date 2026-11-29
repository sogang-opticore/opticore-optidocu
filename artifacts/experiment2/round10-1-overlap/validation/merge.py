from pathlib import Path
import json
v=Path('artifacts/experiment2/round10-1-overlap/validation');m=v/'mixed';L=lambda p:[json.loads(x) for x in p.read_text().splitlines()];old=v.parent.parent/'round08-validation/row.jsonl';assert {x['id']:x for x in L(old)}=={x['id']:x for x in L(m/'80.jsonl')}
for n in (0,80):
 p=v/f'{n}.jsonl';s=[x for x in L(p) if 'CURRENT' in x['id']]+L(m/p.name);assert len(s)==100;p.write_text(''.join(json.dumps(x)+'\n' for x in s))
p=v/'score_overlap.py';p.write_text(p.read_text().replace("assert set(load(out/'80.jsonl'))==set(baseline)","assert load(out/'80.jsonl')==baseline"))