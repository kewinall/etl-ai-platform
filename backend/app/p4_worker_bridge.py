"""Internal one-shot P4 worker commands; no HTTP or automatic dispatch.

The trusted host calls this in the API image over docker exec. Lease tokens
arrive on stdin, never argv or files. The prepared bundle is a tar stream
without credentials and must be executed only after the started-task gate.
"""
import argparse
import json
import os
import sys
import tarfile
from hashlib import sha256
from io import BytesIO
from uuid import UUID, uuid4

from app import (
    p4_final_verification,
    p4_publication_attempt,
    p4_staging_attempt,
    p4_staging_verification,
    p4_write_intent,
    queue,
)
from app.contracts import DomainError, canonical, digest


def _lease():
    value = sys.stdin.readline(257).rstrip('\n')
    if not 32 <= len(value) <= 256 or '\r' in value:
        raise DomainError(409, 'WORKER_FENCED', '工作租約無效。')
    return value


def _add(archive, name: str, content: bytes):
    header = tarfile.TarInfo(name)
    header.size = len(content)
    header.mode = 0o600
    header.uid = header.gid = header.mtime = 0
    archive.addfile(header, BytesIO(content))


def bundle_members(prepared):
    """Build a fixed, checked member list; no caller-controlled tar names."""
    hpl = prepared['hpl']
    manifest = prepared['manifest']
    if (sha256(hpl).hexdigest() != manifest['bound_hpl_sha256']
            or digest({key: value for key, value in manifest.items()
                       if key != 'manifest_digest'}) != manifest['manifest_digest']
            or manifest['run_id'] != prepared['run_id']
            or manifest['staging_only'] is not True
            or manifest['final_write_authorized'] is not False):
        raise DomainError(409, 'P4_STAGING_BUNDLE_INVALID',
                          'staging 產物摘要或範圍不一致。')
    sources = prepared['sources']
    bindings = manifest.get('source_bindings')
    if (not 1 <= len(sources) <= 2 or not isinstance(bindings, list)
            or len(sources) != len(bindings)):
        raise DomainError(409, 'P4_STAGING_SOURCE_SCOPE',
                          'staging 來源數量不正確。')
    files = []
    members = [('bound.hpl', hpl)]
    for position, ((node_id, content), binding) in enumerate(
            zip(sources.items(), bindings, strict=True), 1):
        if (not isinstance(content, bytes)
                or sha256(content).hexdigest() != binding.get('source_sha256')):
            raise DomainError(409, 'P4_STAGING_SOURCE_INTEGRITY',
                              'staging 來源原檔摘要不一致。')
        name = f'source-{position:02d}'
        files.append({'node_id': node_id, 'source_id': binding['source_id'], 'name': name,
                      'sha256': sha256(content).hexdigest(), 'bytes': len(content)})
        members.append((name, content))
    envelope = {'intent_id': prepared['intent_id'], 'run_id': prepared['run_id'],
                'task_id': prepared['task_id'], 'epoch': prepared['epoch'],
                'external_result': 'UNKNOWN', 'manifest': manifest,
                'source_files': files}
    members.insert(0, ('bundle.json', canonical(envelope)))
    return members


def main():
    parser = argparse.ArgumentParser(description='Internal P4 one-shot worker bridge')
    parser.add_argument('action', choices=('claim', 'heartbeat', 'begin', 'prepare',
                                           'verify', 'reserve', 'finalize'))
    parser.add_argument('--task-id', type=UUID)
    parser.add_argument('--worker-id', type=UUID)
    parser.add_argument('--epoch', type=int)
    args = parser.parse_args()
    if args.action == 'claim':
        if any((args.task_id, args.worker_id, args.epoch)):
            raise DomainError(422, 'WORKER_COMMAND_INVALID', '領取工作不接受其他參數。')
        if os.environ.get('ETL_AI_P4_WORKER_ENABLED') != 'enabled':
            raise DomainError(409, 'CAPABILITY_NOT_READY', 'P4 worker 尚未開放。')
        task = queue.claim('HOP', uuid4(), 'P4_EXECUTION')
        print(json.dumps({**task, 'claimed': True}, default=str)
              if task else json.dumps({'claimed': False}))
        return
    if not all((args.task_id, args.worker_id, args.epoch)):
        raise DomainError(422, 'WORKER_COMMAND_INVALID', '缺少工作識別或版本。')
    lease = _lease()
    if args.action == 'heartbeat':
        queue.worker_update(args.task_id, args.worker_id, args.epoch, lease)
        print(json.dumps({'heartbeat': 'accepted', 'task_id': str(args.task_id),
                          'epoch': args.epoch}))
    elif args.action == 'begin':
        print(json.dumps(p4_write_intent.begin_write(
            args.task_id, args.worker_id, args.epoch, lease)))
    elif args.action in ('verify', 'finalize'):
        raw = sys.stdin.readline(4097)
        if not raw.endswith('\n') or len(raw) > 4096 or sys.stdin.read(1):
            raise DomainError(422, 'P4_VERIFIER_EVIDENCE_INVALID',
                              '獨立核對證據格式不正確。')
        evidence = json.loads(raw)
        outcome = (p4_staging_verification.record(
            args.task_id, args.worker_id, args.epoch, lease, evidence)
            if args.action == 'verify' else p4_final_verification.record(
                args.task_id, args.worker_id, args.epoch, lease, evidence))
        print(json.dumps(outcome))
    elif args.action == 'reserve':
        if sys.stdin.read(1):
            raise DomainError(422, 'WORKER_COMMAND_INVALID',
                              '發布保留不接受其他輸入。')
        print(json.dumps(p4_publication_attempt.reserve_once(
            args.task_id, args.worker_id, args.epoch, lease)))
    else:
        prepared = p4_staging_attempt.prepare_once(
            args.task_id, args.worker_id, args.epoch, lease)
        with tarfile.open(fileobj=sys.stdout.buffer, mode='w|') as archive:
            for name, content in bundle_members(prepared):
                _add(archive, name, content)


if __name__ == '__main__':
    try:
        main()
    except (DomainError, OSError, ValueError, KeyError, TypeError) as error:
        code = error.code if isinstance(error, DomainError) else 'WORKER_BRIDGE_FAILED'
        print('P4 worker bridge refused: ' + code, file=sys.stderr)
        raise SystemExit(1) from None
