"""Local contract tests for atomic, restricted trial credential generation."""
import os
import stat
import tempfile
from pathlib import Path

from p4_runtime_roles import create_user_sql
from p4_runtime_secrets import ROLES, provision_once, read


def run():
    with tempfile.TemporaryDirectory(prefix='etl-ai-p4-runtime-secrets-') as name:
        parent = Path(name)
        parent.chmod(0o700)
        store = parent / 'p4-runtime'
        assert provision_once(store) is True
        first = {role: read(role, store) for role in ROLES}
        assert len(set(first.values())) == len(ROLES)
        assert all(len(value) == 64 for value in first.values())
        assert provision_once(store) is False
        assert first == {role: read(role, store) for role in ROLES}
        assert stat.S_IMODE(store.stat().st_mode) == 0o700
        assert all(stat.S_IMODE((store / role).stat().st_mode) == 0o600
                   for role in ROLES)
        sql = create_user_sql(ROLES['runner'], first['runner'], bytes(range(16)))
        assert first['runner'].decode() not in sql
        assert "IDENTIFIED BY 'sha512" in sql and " SALT '000102030405060708090a0b0c0d0e0f'" in sql
        (store / 'runner').chmod(0o644)
        try:
            read('runner', store)
        except RuntimeError:
            pass
        else:
            raise AssertionError('world-readable credential accepted')
        (store / 'runner').chmod(0o600)
        (store / 'fencer').unlink()
        os.symlink(parent / 'nonexistent', store / 'fencer')
        try:
            provision_once(store)
        except RuntimeError:
            pass
        else:
            raise AssertionError('symlink credential accepted')
    print('P4 runtime credential store PASS')


if __name__ == '__main__':
    run()
