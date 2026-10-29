"""Privileged host entrypoint. Never accepts caller-supplied stop evidence."""
import argparse
import fcntl
import json
from uuid import UUID

from trial_ops import (
    PROJECT,
    STATE,
    app_command,
    compose,
    current,
    now,
    private_json,
    run,
)


def stopped_evidence(rows):
    if not rows:
        raise RuntimeError('parser container missing; stop cannot be proven')
    evidence=[]
    for row in rows:
        labels=row['Config'].get('Labels') or {}
        state=row['State']
        if labels.get('com.docker.compose.project')!=PROJECT or labels.get('com.docker.compose.service')!='parser':
            raise RuntimeError('container ownership mismatch')
        if state['Running'] or state['Pid']!=0 or state['Status'] not in {'exited','dead'}:
            raise RuntimeError('parser is not stopped')
        evidence.append({'project':PROJECT,'service':'parser','container':row['Id'],'running':False,
                         'pid':0,'status':state['Status'],'finished_at':state['FinishedAt']})
    return evidence


def main():
    parser=argparse.ArgumentParser(description='Stop parser and abandon one UNKNOWN attempt without replay.')
    parser.add_argument('--attempt',type=UUID,required=True)
    parser.add_argument('--epoch',type=int,required=True)
    parser.add_argument('--reason',required=True)
    parser.add_argument('--operator',type=UUID,required=True)
    args=parser.parse_args()
    if not 10<=len(args.reason.strip())<=1000:
        raise RuntimeError('reason must contain 10-1000 characters')
    with (STATE/'operations.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        record=current()
        if 'parser' not in record['release']['config']['services']:
            raise RuntimeError('current release has no managed parser service')
        app_command(record,'pause')
        compose(record,'stop','parser')
        ids=run(['docker','ps','-aq','--filter',f'label=com.docker.compose.project={PROJECT}',
                 '--filter','label=com.docker.compose.service=parser']).split()
        evidence=stopped_evidence(json.loads(run(['docker','inspect',*ids]))) if ids else stopped_evidence([])
        payload={'operator_id':str(args.operator),'attempt_id':str(args.attempt),'epoch':args.epoch,'reason':args.reason,'evidence':evidence}
        # No HTTP endpoint: only the host operator can invoke the internal reconciliation command.
        output=run(['docker','compose','-p',PROJECT,'-f',record['config_path'],'run','--rm','--no-deps','-T',
                    'api','python','-m','app.parser_reconcile'],input=json.dumps(payload).encode())
        result=json.loads(output.splitlines()[-1])
        private_json(STATE/'evidence'/f'parser-reconcile-{args.attempt}.json',{'observed_at':now(),**payload,'result':result})
        print(json.dumps(result))


if __name__=='__main__':
    main()
