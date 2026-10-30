"""Host-only, short-lived P0 trial proof issuer; never receives a web credential."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import p4_credentials as credentials
import p4_verifier_probe as probe


def issue(project_id, environment_id, connection_id):
    original = credentials.lookup(project_id, environment_id, connection_id)
    if (original['credential_state'] != 'UNPROVISIONED' or
            original['credential_source'] != 'STAGED_HOST' or
            original['database_name'] != 'AIServer'):
        raise RuntimeError('trial connection is not eligible for P0 proof')
    observations = probe.run_roles(('verifier', 'runner'))
    for role in ('verifier', 'runner'):
        observed = observations.get(role)
        if (not isinstance(observed, dict) or
                observed.get('result') != role.upper() + '_SELECT_PASS' or
                observed.get('role') != credentials.ROLES[role] or
                observed.get('image') != probe.IMAGE):
            raise RuntimeError('role probe did not pass')
    current = credentials.lookup(project_id, environment_id, connection_id)
    stable = ('project_id', 'environment_id', 'id', 'secret_id', 'version',
              'credential_state', 'credential_source', 'endpoint_host',
              'endpoint_port', 'database_name')
    if any(current[key] != original[key] for key in stable):
        raise RuntimeError('connection changed during proof')
    root = Path(__file__).resolve().parents[1]
    db_id = subprocess.run(
        ['docker', 'compose', '-p', 'etl-ai-trial', '-f', str(root / 'compose.yaml'),
         'ps', '-q', 'db'], check=True, capture_output=True, text=True).stdout.strip()
    if not db_id:
        raise RuntimeError('trial database unavailable')
    proof_id = uuid4()
    # Every interpolated identifier is a validated UUID from the scoped catalog.
    # INSERT SELECT rechecks state/version/destination at the write boundary.
    query = ("INSERT INTO connection_proofs (id,project_id,environment_id,"
             "connection_id,connection_version,secret_id,endpoint_host,"
             "endpoint_port,database_name,credential_source,runner_verified,"
             "verifier_verified,probe_image_digest,verified_at,expires_at) "
             "SELECT '" + str(proof_id) + "',project_id,environment_id,id,"
             "version,secret_id,endpoint_host,endpoint_port,database_name,"
             "'P0_LAB',true,true,'" + probe.IMAGE + "',now(),now()+interval '15 minutes' "
             "FROM environment_connections WHERE project_id='" + str(original['project_id']) +
             "' AND environment_id='" + str(original['environment_id']) +
             "' AND id='" + str(original['id']) +
             "' AND secret_id='" + str(original['secret_id']) +
             "' AND version=" + str(int(original['version'])) +
             " AND credential_state='UNPROVISIONED' AND credential_source='STAGED_HOST' "
             "AND endpoint_host='vertica-lab' AND endpoint_port=5433 "
             "AND database_name='AIServer' RETURNING id")
    result = subprocess.run(
        ['docker', 'exec', db_id, 'psql', '-X', '-A', '-t', '-v', 'ON_ERROR_STOP=1',
         '-U', 'etl_ai', '-d', 'etl_ai', '-c', query],
        check=True, capture_output=True, text=True)
    if result.stdout.strip() != str(proof_id) + '\nINSERT 0 1':
        raise RuntimeError('scoped proof insert did not affect one connection')
    return {'result': 'P4_TWO_ROLE_PROOF_ISSUED', 'proof_id': str(proof_id),
            'connection_id': str(original['id']), 'expires_in_minutes': 15}


def main():
    parser = argparse.ArgumentParser(description='Issue short-lived P4 trial proof')
    parser.add_argument('--project-id', required=True)
    parser.add_argument('--environment-id', required=True)
    parser.add_argument('--connection-id', required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(issue(args.project_id, args.environment_id,
                               args.connection_id), sort_keys=True))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print('P4 proof refused: ' + str(error), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
