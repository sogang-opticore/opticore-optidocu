"""Send a model request to the existing model client in a team server checkout."""
import hashlib
import json
import shlex
import subprocess
from pathlib import Path

from optidocu.llm import client
from optidocu.llm.client import LLMConfig, ModelError


# The server reads its own credentials. Only public settings, model output and usage return.
REMOTE = """
import hashlib, json, sys
from pathlib import Path
from optidocu.llm import client
cfg = client.load_config()
if (hashlib.sha256(Path(client.__file__).read_bytes()).hexdigest() != sys.argv[1]
    or cfg.provider != 'deepseek' or cfg.model != client.DEFAULT_MODEL['deepseek']
    or cfg.json_mode != 'object' or not cfg.api_key
    or cfg.base_url not in {client.DEFAULT_BASE_URL['deepseek'], client.DEFAULT_BASE_URL['deepseek'] + '/v1'}):
    sys.exit('Unexpected model client or configuration')
if sys.argv[2] == 'settings':
    result = {k: getattr(cfg, k) for k in ('provider', 'model', 'json_mode', 'max_tokens', 'timeout')}
else:
    request = json.load(sys.stdin)
    if (request.get('model') != cfg.model or request.get('max_tokens') != cfg.max_tokens
        or request.get('response_format', {}).get('type') != 'json_object'):
        sys.exit('Request settings disagree with server configuration')
    audit = {}
    try:
        body = client.ModelClient(cfg)._post(request, audit)
        usage = body.get('usage') or {}
        choices = [{'finish_reason': c.get('finish_reason'),
                    'message': {'content': (c.get('message') or {}).get('content')}}
                   for c in (body.get('choices') or [])]
        result = {'response': {'id': body.get('id'), 'model': body.get('model'), 'choices': choices,
                               'usage': {k: usage[k] for k in ('prompt_tokens', 'completion_tokens',
                                        'total_tokens', 'prompt_cache_hit_tokens', 'prompt_cache_miss_tokens')
                                         if isinstance(usage.get(k), int)}}}
    except client.ModelError as exc:
        result = {'error': str(exc)}
    result['audit'] = {k: audit[k] for k in ('http_status', 'resolved_model', 'request_id', 'usage') if k in audit}
print(json.dumps(result, ensure_ascii=False))
"""


class SSHTransport:
    def __init__(self, host, checkout, identity=None):
        self.client_sha256 = hashlib.sha256(Path(client.__file__).read_bytes()).hexdigest()
        self.ssh = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10"]
        if identity:
            self.ssh.extend(["-i", identity])
        self.ssh.extend(["--", host])
        self.command = (f"cd {shlex.quote(checkout)} && PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 "
                        f".venv/bin/python -c {shlex.quote(REMOTE)} {self.client_sha256}")

    def exchange(self, mode, payload, timeout):
        try:
            reply = subprocess.run([*self.ssh, f"{self.command} {mode}"],
                                   input=json.dumps(payload, ensure_ascii=False) if payload else "",
                                   capture_output=True, text=True, timeout=timeout, check=True)
            return json.loads(reply.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise ModelError(f"SSH model client failed during {mode} ({type(exc).__name__})") from None

    def settings(self):
        info = self.exchange("settings", None, 30)
        self.timeout = info["timeout"] + 30
        return LLMConfig(**info, api_key=None, base_url="")

    def post(self, payload, audit):
        result = self.exchange("post", payload, self.timeout)
        audit.update(result["audit"])
        if "error" in result:
            raise ModelError(result["error"])
        return result["response"]
