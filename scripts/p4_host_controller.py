"""Trusted host orchestration for one P4 Run; external result remains UNKNOWN.

The bridge runs inside the API container and owns PostgreSQL. This module
keeps the lease only in host memory, pulses it while a bounded staging action
runs, and requires a fresh host gate on both sides of grant consumption. It is
not an automatic queue poller or a final-table publisher.
"""
import hashlib
import json
import re
import subprocess
import threading
from contextlib import nullcontext
from pathlib import Path
from uuid import UUID

from p4_bound_bundle import MAX_ARCHIVE, read_archive
from p4_execution_gate import check_started_task, check_task


def _uuid(value):
    parsed = UUID(value)
    if str(parsed) != value:
        raise RuntimeError('noncanonical P4 identity')
    return value


class DockerBridge:
    """Invoke the fixed internal bridge; the lease travels only on stdin."""

    def __init__(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            ['docker', 'compose', '-p', 'etl-ai-trial', '-f',
             str(root / 'compose.yaml'), 'ps', '-q', 'api'],
            capture_output=True, text=True, timeout=15, check=False)
        container = result.stdout.strip()
        if result.returncode != 0 or not re.fullmatch(r'[0-9a-f]{12,64}', container):
            raise RuntimeError('P4 trial API container unavailable')
        inspected = subprocess.run(
            ['docker', 'inspect', container, '--format',
             ('{{.State.Status}}|{{index .Config.Labels "com.docker.compose.project"}}|'
              '{{index .Config.Labels "com.docker.compose.service"}}')],
            capture_output=True, text=True, timeout=15, check=False)
        if inspected.returncode != 0 or inspected.stdout.strip() != 'running|etl-ai-trial|api':
            raise RuntimeError('P4 bridge container outside trial scope')
        self.container = container

    def _command_prefix(self):
        return ['docker', 'exec', '-i', self.container]

    def _call(self, action, claim=None, evidence=None):
        command = self._command_prefix() + ['python', '-m',
                                            'app.p4_worker_bridge', action]
        lease = None
        if claim is not None:
            command.extend(['--task-id', _uuid(claim['id']),
                            '--worker-id', _uuid(claim['worker_id']),
                            '--epoch', str(claim['epoch'])])
            lease = (claim['lease_token'] + '\n').encode()
        if evidence is not None:
            if action not in {'verify', 'finalize'} or claim is None or not isinstance(evidence, dict):
                raise RuntimeError('P4 verifier command invalid')
            encoded = json.dumps(evidence, sort_keys=True, separators=(',', ':'),
                                 ensure_ascii=False, allow_nan=False).encode()
            if len(encoded) > 4094 or b'\n' in encoded:
                raise RuntimeError('P4 verifier evidence oversized')
            lease += encoded + b'\n'
        try:
            result = subprocess.run(command, input=lease, capture_output=True,
                                    timeout=30, check=False)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError('P4 bridge timed out; task needs reconciliation') from error
        if result.returncode != 0:
            raise RuntimeError('P4 bridge refused ' + action + '; task needs reconciliation')
        if action == 'prepare':
            if not result.stdout or len(result.stdout) > MAX_ARCHIVE:
                raise RuntimeError('P4 bridge archive missing or oversized')
            return result.stdout
        try:
            return json.loads(result.stdout)
        except (UnicodeError, ValueError) as error:
            raise RuntimeError('P4 bridge reply malformed') from error

    def claim(self):
        return self._call('claim')

    def heartbeat(self, claim):
        return self._call('heartbeat', claim)

    def begin(self, claim):
        return self._call('begin', claim)

    def prepare(self, claim):
        return self._call('prepare', claim)

    def record(self, claim, evidence):
        return self._call('verify', claim, evidence)

    def reserve(self, claim):
        return self._call('reserve', claim)

    def finalize(self, claim, evidence):
        return self._call('finalize', claim, evidence)


class HostGate:
    """Apply the live connection, authorization and task lease rechecks."""

    @staticmethod
    def check_task(task_id, worker_id, epoch, lease):
        return check_task(task_id, worker_id, epoch, lease)

    @staticmethod
    def check_started_task(task_id, worker_id, epoch, lease):
        return check_started_task(task_id, worker_id, epoch, lease)


class Heartbeat:
    def __init__(self, bridge, claim, interval=10):
        self.bridge, self.claim, self.interval = bridge, claim, interval
        self.stop_event = threading.Event()
        self.lost = threading.Event()
        self.count = 0
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self.stop_event.wait(self.interval):
            try:
                reply = self.bridge.heartbeat(self.claim)
                if (reply != {'heartbeat': 'accepted', 'task_id': self.claim['id'],
                              'epoch': self.claim['epoch']}):
                    raise RuntimeError('P4 heartbeat reply mismatch')
                self.count += 1
            except (RuntimeError, OSError, ValueError, KeyError):
                self.lost.set()
                return

    def __enter__(self):
        self.thread.start()
        return self

    def check(self):
        if self.lost.is_set():
            raise RuntimeError('P4 heartbeat lost; retain UNKNOWN for reconciliation')

    def __exit__(self, *_):
        self.stop_event.set()
        self.thread.join(timeout=35)
        if self.thread.is_alive():
            self.lost.set()


def _scope(claim):
    if not claim.get('claimed'):
        raise RuntimeError('P4 task not claimed')
    for key in ('id', 'worker_id', 'run_id'):
        _uuid(claim[key])
    if (claim.get('purpose') != 'P4_EXECUTION' or claim.get('kind') != 'HOP'
            or claim.get('status') != 'RUNNING'
            or not isinstance(claim.get('epoch'), int) or claim['epoch'] < 1
            or not isinstance(claim.get('lease_token'), str)
            or not 32 <= len(claim['lease_token']) <= 256
            or any(c in claim['lease_token'] for c in '\r\n')):
        raise RuntimeError('P4 claim shape invalid')
    return {'run_id': claim['run_id'], 'task_id': claim['id'],
            'epoch': claim['epoch']}


def run_one(bridge, gate, provision, stage, environment=nullcontext, *,
            interval=10, publish=None, stage_only=False):
    """Execute at most one claimed staging attempt with no automatic retry.

    ``environment`` starts the fixed trial destination and supplies cleanup.
    ``provision`` creates the scoped empty staging table. The started gate is
    repeated after provisioning, directly before ``stage`` runs Hop. ``stage``
    must abort on a raised heartbeat check, validate the isolated Hop and
    independent verifier outcomes, and never write final/ledger.
    Neither a successful stage nor an exception releases the P4 queue slot.
    A verified stage reserves one immutable publication attempt, but this
    controller only issues the external final/ledger write when an explicit
    trusted publisher is supplied. It never marks the Run committed.
    ``stage_only`` is the isolated physical staging gate; it records a receipt
    without reserving publication and leaves the consumed Run UNKNOWN.
    """
    if stage_only and publish is not None:
        raise ValueError('stage-only gate cannot publish')
    claimed = bridge.claim()
    if claimed == {'claimed': False}:
        return {'claimed': False}
    scope = _scope(claimed)
    with Heartbeat(bridge, claimed, interval) as pulse, environment(claimed):
        pulse.check()
        before = gate.check_task(scope['task_id'], claimed['worker_id'],
                                 scope['epoch'], claimed['lease_token'])
        if (before.get('result') != 'P4_TASK_BOUND_CHECK_PASS' or
                before.get('task_id') != scope['task_id'] or
                before.get('run_id') != scope['run_id'] or
                before.get('epoch') != scope['epoch'] or
                before.get('write_authorized') is not False):
            raise RuntimeError('P4 pre-grant gate scope mismatch')
        pulse.check()
        intent = bridge.begin(claimed)
        if (intent.get('run_id') != scope['run_id'] or
                intent.get('task_id') != scope['task_id'] or
                intent.get('epoch') != scope['epoch'] or
                intent.get('grant_consumed') is not True or
                intent.get('external_result') != 'UNKNOWN' or
                intent.get('write_authorized') is not False):
            raise RuntimeError('P4 consumed grant reply invalid')
        pulse.check()
        raw = bridge.prepare(claimed)
        # The started gate pins these two immutable digests to the task.
        after = gate.check_started_task(scope['task_id'], claimed['worker_id'],
                                        scope['epoch'], claimed['lease_token'])
        if (after.get('result') != 'P4_STAGING_BOUND_CHECK_PASS' or
                after.get('task_id') != scope['task_id'] or
                after.get('run_id') != scope['run_id'] or
                after.get('epoch') != scope['epoch'] or
                after.get('write_authorized') is not False):
            raise RuntimeError('P4 started gate scope mismatch')
        scope.update(staging_manifest_digest=after['staging_manifest_digest'],
                     bound_hpl_sha256=after['bound_hpl_sha256'],
                     staging_schema=after['staging_schema'])
        envelope, members = read_archive(raw, **scope)
        if envelope['intent_id'] != intent['intent_id']:
            raise RuntimeError('P4 bundle intent mismatch')
        scope['staging_table'] = envelope['manifest']['staging_table']
        pulse.check()
        provision(scope, envelope, members, pulse.check)
        pulse.check()
        if gate.check_started_task(scope['task_id'], claimed['worker_id'],
                                   scope['epoch'], claimed['lease_token']) != after:
            raise RuntimeError('P4 staging binding changed before Hop')
        pulse.check()
        result = stage(scope, envelope, members, pulse.check)
        pulse.check()
        if (result.get('run_id') != scope['run_id'] or
                result.get('task_id') != scope['task_id'] or
                result.get('epoch') != scope['epoch'] or
                result.get('final_write') is not False or
                result.get('independent_verification') != 'PASS' or
                not isinstance(result.get('evidence'), dict)):
            raise RuntimeError('P4 staging result scope mismatch')
        pulse.check()
        receipt = bridge.record(claimed, result['evidence'])
        expected_digest = hashlib.sha256(json.dumps(
            result['evidence'], sort_keys=True, separators=(',', ':'),
            ensure_ascii=False, allow_nan=False).encode()).hexdigest()
        if (receipt.get('status') != 'STAGING_VERIFIED' or
                receipt.get('run_id') != scope['run_id'] or
                receipt.get('task_id') != scope['task_id'] or
                receipt.get('epoch') != scope['epoch'] or
                receipt.get('evidence_digest') != expected_digest or
                receipt.get('external_result') != 'UNKNOWN' or
                receipt.get('final_write') is not False):
            raise RuntimeError('P4 verification receipt mismatch')
        scope['staging_evidence_digest'] = receipt['evidence_digest']
        if stage_only:
            pulse.check()
            return {'claimed': True, 'run_id': scope['run_id'],
                    'staging_attempt': 'COMPLETED',
                    'publication_attempt': 'NOT_RESERVED',
                    'external_result': 'UNKNOWN',
                    'independent_verification': 'PASS',
                    'evidence_digest': receipt['evidence_digest'],
                    'automatic_replay': False, 'heartbeat_count': pulse.count}
        pulse.check()
        if gate.check_started_task(scope['task_id'], claimed['worker_id'],
                                   scope['epoch'], claimed['lease_token']) != after:
            raise RuntimeError('P4 staging binding changed before reservation')
        pulse.check()
        reservation = bridge.reserve(claimed)
        if (reservation.get('status') != 'PUBLICATION_ATTEMPT_RESERVED' or
                reservation.get('run_id') != scope['run_id'] or
                reservation.get('task_id') != scope['task_id'] or
                reservation.get('epoch') != scope['epoch'] or
                reservation.get('intent_id') != intent['intent_id'] or
                reservation.get('external_result') != 'UNKNOWN' or
                reservation.get('final_write') is not False or
                reservation.get('automatic_replay') is not False or
                not re.fullmatch(r'[0-9a-f]{64}',
                                 reservation.get('contract_digest', '')) or
                not isinstance(reservation.get('contract'), dict) or
                hashlib.sha256(json.dumps(reservation['contract'], sort_keys=True,
                                          separators=(',', ':'), ensure_ascii=False,
                                          allow_nan=False).encode()).hexdigest() !=
                reservation['contract_digest']):
            raise RuntimeError('P4 publication reservation mismatch')
        publication = None
        if publish is not None:
            pulse.check()
            if gate.check_started_task(scope['task_id'], claimed['worker_id'],
                                       scope['epoch'], claimed['lease_token']) != after:
                raise RuntimeError('P4 staging binding changed before final write')
            pulse.check()
            publication = publish(scope, reservation, pulse.check)
            pulse.check()
            if (publication.get('run_id') != scope['run_id'] or
                    publication.get('task_id') != scope['task_id'] or
                    publication.get('epoch') != scope['epoch'] or
                    publication.get('contract_digest') != reservation['contract_digest'] or
                    publication.get('independent_final_verification') != 'PASS' or
                    publication.get('external_result') != 'UNKNOWN' or
                    not isinstance(publication.get('evidence'), dict)):
                raise RuntimeError('P4 final verification reply mismatch')
            final_receipt = bridge.finalize(claimed, publication['evidence'])
            final_digest = hashlib.sha256(json.dumps(
                publication['evidence'], sort_keys=True, separators=(',', ':'),
                ensure_ascii=False, allow_nan=False).encode()).hexdigest()
            if (final_receipt.get('status') != 'FINAL_VERIFIED' or
                    final_receipt.get('run_id') != scope['run_id'] or
                    final_receipt.get('task_id') != scope['task_id'] or
                    final_receipt.get('epoch') != scope['epoch'] or
                    final_receipt.get('evidence_digest') != final_digest or
                    final_receipt.get('external_result') != 'UNKNOWN' or
                    final_receipt.get('automatic_replay') is not False):
                raise RuntimeError('P4 final receipt mismatch')
    pulse.check()
    result = {'claimed': True, 'run_id': scope['run_id'],
            'staging_attempt': 'COMPLETED',
            'publication_attempt': 'RESERVED',
            'publication_contract_digest': reservation['contract_digest'],
            'external_result': 'UNKNOWN',
            'independent_verification': 'PASS',
            'evidence_digest': receipt['evidence_digest'],
            'automatic_replay': False, 'heartbeat_count': pulse.count}
    if publication is not None:
        result['independent_final_verification'] = 'PASS'
        result['final_evidence_digest'] = final_receipt['evidence_digest']
    return result
