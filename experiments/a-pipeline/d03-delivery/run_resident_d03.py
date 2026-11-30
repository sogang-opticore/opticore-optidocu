"""Generate from the development fixture already resident on the team server, then verify requests locally."""
import argparse
import hashlib
import json
import shlex
import subprocess
from pathlib import Path

from optidocu.a_pipeline import a2
from run import ROOT, digest, intake, write_json
from run_api import run_arm
from ssh_api import SSHTransport


# Only model instructions, document hashes, input hashes and the arm name go to the
# server. Its development kit supplies the RFQ and the body of the request email.
REMOTE = """
import contextlib, hashlib, json, runpy, sys, tempfile
from pathlib import Path
from optidocu.a_pipeline import a2
from optidocu.llm import client
params = json.load(sys.stdin)
kit = Path.home() / 'team-workspaces/dev8-lab/cases/D03'
for doc in params['documents']:
    data = (kit / 'inbox' / Path(doc['path']).name).read_bytes()
    if hashlib.sha256(data).hexdigest() != doc['sha256']:
        raise ValueError('Server fixture differs from the frozen development input')
with tempfile.TemporaryDirectory() as tmp:
    with contextlib.redirect_stdout(sys.stderr):
        runpy.run_path('scripts/dev8.py')['run_intake'](kit, Path(tmp), model=False)
    chunks = json.loads((Path(tmp) / 'sources.json').read_text())
table = [c for c in chunks if c['filename'] == 'rfq.md' and c.get('kind') == 'table_row'
         and c['locator'].get('start') in range(15,22)]
arm = params['arm']
if arm not in ('table','table-mail') or len(table) != 7:
    raise ValueError('Unexpected input')
rows = [c for c in chunks if c in table or (arm == 'table-mail' and c['filename'] == 'request-mail.md')]
def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
normalized = [{k:v for k,v in row.items() if k not in ('document_id','chunk_id')} for row in rows]
if digest(normalized) != params['source_sha256']:
    raise ValueError('Server A1 source hash mismatch; no model request sent')
cfg = client.load_config()
if (hashlib.sha256(Path(client.__file__).read_bytes()).hexdigest() != params['model_client_sha256']
    or cfg.provider != 'deepseek' or cfg.model != client.DEFAULT_MODEL['deepseek'] or not cfg.api_key
    or cfg.json_mode != 'object' or cfg.base_url not in {client.DEFAULT_BASE_URL['deepseek'],client.DEFAULT_BASE_URL['deepseek']+'/v1'}):
    raise ValueError('Unexpected server model configuration')
calls = []
class ResidentClient(client.ModelClient):
    def complete(self, stage, instruction, payload, schema, **kwargs):
        return super().complete(stage, params['instructions'][stage], payload, schema, **kwargs)
    def _post(self, payload, audit):
        checksum = digest(payload)
        if audit['stage'] == 'A2.extract' and checksum != params['extract_request_sha256']:
            raise ValueError('Extraction request hash mismatch; no model request sent')
        response = super()._post(payload, audit)
        calls.append({'request_sha256':checksum, 'response':response,
                      'audit':{k:audit[k] for k in ('request_id','resolved_model','usage') if k in audit}})
        return response
if not params['preflight']:
    a2.extract(ResidentClient(cfg), rows, pending=[])
print(json.dumps({'source_sha256':digest(normalized), 'calls':calls}, ensure_ascii=False))
"""


class FirstRequest(Exception):
    pass


def run(args):
    transport = SSHTransport(args.ssh_host, args.server_checkout)
    config = transport.settings()
    arms, provenance = intake()
    baseline = json.loads(Path(__file__).with_name('run-01.json').read_text())
    directory = ROOT / 'artifacts/d03-delivery' / f'api-{args.run_number:02d}'
    if not args.preflight:
        directory.mkdir(parents=True, exist_ok=False)
    info = {**provenance, 'provider':config.provider, 'model':config.model, 'json_mode':config.json_mode,
            'max_tokens':config.max_tokens, 'transport':'server-resident-d03', 'arms':{},
            'model_client_sha256':transport.client_sha256,
            'runner_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'a2_sha256':hashlib.sha256(Path(a2.__file__).read_bytes()).hexdigest(),
            'git_head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()}
    for arm,chunks in arms.items():
        normalized = [{k:v for k,v in c.items() if k not in {'document_id','chunk_id'}} for c in chunks]
        source_hash = digest(normalized)
        if source_hash != baseline['arms'][arm]['sources_sha256']:
            raise ValueError('Local D03 source hash mismatch')
        from optidocu.llm.client import ModelClient
        class Capture(ModelClient):
            def _post(self, payload, audit):
                raise FirstRequest(digest(payload))
        try:
            a2.extract(Capture(config), chunks, pending=[])
        except FirstRequest as exc:
            extract_hash = exc.args[0]
        else:
            raise ValueError('Expected an extraction request')
        params = {'documents':provenance['documents'], 'arm':arm, 'source_sha256':source_hash,
                  'extract_request_sha256':extract_hash, 'model_client_sha256':transport.client_sha256,
                  'instructions':{'A2.extract':a2._EXTRACT+'\n'+a2._SUPPORTING_QUOTES, 'A2.consolidate':a2._COMPARE},
                  'preflight':args.preflight}
        command = (f'cd {shlex.quote(args.server_checkout)} && PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 '
                   f'.venv/bin/python -c {shlex.quote(REMOTE)}')
        out = subprocess.run([*transport.ssh,command],input=json.dumps(params,ensure_ascii=False),
                             text=True,capture_output=True,timeout=4*config.timeout+30)
        if out.returncode:
            raise RuntimeError(out.stderr[-1500:])
        observed = json.loads(out.stdout)
        if args.preflight:
            print(arm, observed['source_sha256'], 'verified on server')
            continue
        write_json(directory / f'{arm}.server.json',observed)
        replies = iter(observed['calls'])
        class Replay:
            def post(self,payload,audit):
                actual=next(replies)
                if digest(payload) != actual['request_sha256']:
                    raise ValueError(f"Server and product requests differ at {audit['stage']}")
                audit.update(actual['audit'])
                return actual['response']
        summary={'source_count':len(chunks),'sources_sha256':source_hash}
        run_arm(config,directory,arm,chunks,summary,Replay())
        if next(replies,None) is not None or summary['status']!='ok':
            raise ValueError('Unmatched server call or unsuccessful replay')
        info['arms'][arm]=summary
        write_json(directory / 'metadata.json',info)
        print(arm, 'all server requests match product replay', flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ssh-host',required=True)
    parser.add_argument('--server-checkout',required=True)
    parser.add_argument('--run-number',required=True,type=int)
    parser.add_argument('--preflight',action='store_true',help='Compare server fixture hashes without a model call')
    run(parser.parse_args())
