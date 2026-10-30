"""Host-only task-bound SELECT probe; it never grants or starts a write."""
import argparse
import json
import subprocess
import sys

import p4_execution_gate as gate
import p4_verifier_probe as probe


def run(task_id, worker_id, epoch, lease_token):
    # Reject a missing or fenced task before starting the isolated lab.
    original = gate.task_binding(task_id, worker_id, epoch, lease_token)

    def before_role(role):
        if role != 'runner':
            raise RuntimeError('only fixed runner SELECT is supported')
        current = gate.check_task(task_id, worker_id, epoch, lease_token)
        if (current.get('result') != 'P4_TASK_BOUND_CHECK_PASS'
                or current.get('write_authorized') is not False
                or any(current.get(key) != original[key] for key in
                       ('task_id', 'project_id', 'environment_id', 'connection_id', 'epoch'))):
            raise RuntimeError('task-bound connection check changed')

    observation = probe.run_roles(('runner',), before_role=before_role)['runner']
    if observation.get('result') != 'RUNNER_SELECT_PASS' or observation.get('credential_copy') is not False:
        raise RuntimeError('runner SELECT evidence invalid')
    return {'result': 'P4_TASK_BOUND_SELECT_PASS', 'task_id': original['task_id'],
            'epoch': original['epoch'], 'role': 'runner',
            'credential_copy': False, 'write_authorized': False}


def main():
    parser = argparse.ArgumentParser(description='P4 task-bound fixed read-only trial probe')
    parser.add_argument('--task-id', required=True)
    parser.add_argument('--worker-id', required=True)
    parser.add_argument('--epoch', required=True, type=int)
    args = parser.parse_args()
    try:
        lease_token = sys.stdin.readline(257).rstrip('\n')
        print(json.dumps(run(args.task_id, args.worker_id, args.epoch, lease_token),
                         sort_keys=True))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print('P4 task SELECT refused: ' + str(error), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
