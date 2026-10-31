"""Host-only P4 UNKNOWN observation bridge; deliberately absent from HTTP."""
import argparse
import json
import sys
from uuid import UUID

from app import p4_reconciliation
from app.contracts import DomainError


def main():
    parser = argparse.ArgumentParser(description='Internal P4 reconciliation bridge')
    parser.add_argument('action', choices=('scope', 'observe'))
    parser.add_argument('--task-id', required=True, type=UUID)
    args = parser.parse_args()
    if args.action == 'scope':
        if sys.stdin.read(1):
            raise DomainError(422, 'P4_RECONCILIATION_COMMAND_INVALID',
                              '查詢範圍不接受輸入。')
        value = p4_reconciliation.observation_scope(args.task_id)
    else:
        raw = sys.stdin.readline(4097)
        if not raw.endswith('\n') or len(raw) > 4096 or sys.stdin.read(1):
            raise DomainError(422, 'P4_OBSERVATION_INVALID',
                              '核對證據格式不正確。')
        value = p4_reconciliation.record_observation(args.task_id, json.loads(raw))
    print(json.dumps(value, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except (DomainError, OSError, ValueError, KeyError, TypeError) as error:
        code = error.code if isinstance(error, DomainError) else 'P4_RECONCILIATION_BRIDGE_FAILED'
        print('P4 reconciliation bridge refused: ' + code, file=sys.stderr)
        raise SystemExit(1) from None
