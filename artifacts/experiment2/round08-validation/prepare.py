from pathlib import Path
import json
out=Path(__file__).parent
old=out.parent/'round01-verified'
meta=json.loads((old/'common.meta.json').read_text()); (out/'settings.json').write_text(json.dumps(meta['settings']))
s=(old/'windows.py').read_text().replace('v1.2/dev','v1.2/validation').replace("q['mode'] != 'history'","q['mode'] == 'mixed'").replace("[('raw',False),('row',True)]","[('row',True)]").replace('len(predictions)==100','len(predictions)==50').replace('params = load_settings().rfq',"from optidocu.b_pipeline.settings import merge\nparams = merge(load_settings(),json.loads((out/'settings.json').read_text())).rfq")
(out/'windows.py').write_text(s)
