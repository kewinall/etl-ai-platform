"""Run one synthetic proposal through the deployed, isolated P3 model socket."""
import json
import re
import subprocess
import sys
from uuid import uuid4

from trial_ops import STATE, compose, current, now, private_json

MODEL_PROGRAM = '''
import json
import threading
from pathlib import Path

from app.ai_gateway import ProposalInput
from app.ai_transport import ModelSocket
from app.contracts import digest

request = ProposalInput(
    version='p3-proposal-input-v1',
    data_policy='SYNTHETIC',
    revision_digest='0' * 64,
    requirements_text=('使用合成來源 synthetic_customers。依 region 分組，計算每個 region 的筆數，'
                       '輸出 region 與 customer_count；只提出設計規則，不執行。'),
    sources=[{'name': 'synthetic_customers', 'fields': [
        {'name': 'region', 'type': 'STRING', 'description': '合成區域代碼'},
        {'name': 'customer_id', 'type': 'STRING', 'description': '合成客戶代碼'},
    ]}],
)
provider = ModelSocket(Path('/run/etl-ai-model/model.sock'))
if not provider.ready():
    raise SystemExit('dedicated model login/socket is not ready')
proposal, usage = provider.call(request, 'gpt-6.1-sol', threading.Event())
rules = [rule for rule in proposal.proposed_rules if rule.operation == 'AGGREGATE'
         and rule.evidence_refs]
if not rules:
    raise SystemExit('synthetic aggregation was not grounded in input evidence')
print(json.dumps({'status': 'PASS', 'model': 'gpt-6.1-sol',
                  'input_digest': digest(request.model_dump(mode='json')),
                  'proposal_digest': digest(proposal.model_dump(mode='json')),
                  'aggregate_rules': len(rules), 'usage': usage}, sort_keys=True))
'''


def main():
    record = current()
    services = record['release']['config']['services']
    if not {'ai-model', 'ai-controller', 'ai-proxy'} <= set(services):
        raise RuntimeError('deployed P3 model services are required')
    controller = compose(record, 'ps', '-q', 'ai-controller')
    if not controller:
        raise RuntimeError('AI controller is not running')
    try:
        result = subprocess.run(
            ['docker', 'exec', '-i', controller, 'python', '-c', MODEL_PROGRAM],
            cwd=STATE.parent, capture_output=True, timeout=630, check=True,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError('model status unknown after timeout; reconcile before replay') from error
    except subprocess.CalledProcessError as error:
        # The model service deliberately hides CLI stderr and prompt details.
        reason = error.stderr.decode(errors='replace').strip()[:300]
        raise RuntimeError(f'P3 model smoke failed: {reason}') from error
    evidence = json.loads(result.stdout)
    if (evidence['status'] != 'PASS' or evidence['model'] != 'gpt-6.1-sol'
            or evidence['aggregate_rules'] < 1
            or any(not re.fullmatch(r'[0-9a-f]{64}', evidence[key])
                   for key in ('input_digest', 'proposal_digest'))):
        raise RuntimeError('invalid model smoke receipt')
    evidence.update({'observed_at': now(), 'release_commit': record['release']['commit']})
    destination = STATE / 'evidence' / f'smoke-p3-model-{uuid4().hex}.json'
    private_json(destination, evidence)
    print(json.dumps({'status': 'PASS', 'evidence': str(destination),
                      'proposal_digest': evidence['proposal_digest'],
                      'usage': evidence['usage']}, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, ValueError, KeyError, json.JSONDecodeError) as error:
        print(f'P3 model smoke: {error}', file=sys.stderr)
        raise SystemExit(1) from error
