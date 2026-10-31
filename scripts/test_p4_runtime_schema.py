"""Security contract for persistent P4 trial table names and grants."""
from p4_runtime_schema import PRIVILEGES, RUNTIME, SCHEMAS, STAGE, TABLE_DDL, TARGET


def run():
    assert SCHEMAS == ('etl_ai_p4_runtime', 'etl_ai_p4_synthetic', 'etl_ai_p4_stage')
    assert 'etl_ai_p4_trial' not in SCHEMAS
    assert 'etl_ai_p0_20261028' not in SCHEMAS
    assert set(TABLE_DDL) == {
        (RUNTIME, 'write_guard'), (RUNTIME, 'batch_ledger'),
        (RUNTIME, 'fenced_runs'), (TARGET, 'copied'),
    }
    for statement in TABLE_DDL.values():
        assert 'PRIMARY KEY' in statement and 'ENABLED' in statement
        assert 'etl_ai_p0_' not in statement
    assert PRIVILEGES[('fencer', 'TABLE', RUNTIME, 'fenced_runs')] == {
        'SELECT', 'INSERT'}
    assert PRIVILEGES[('verifier', 'TABLE', TARGET, 'copied')] == {'SELECT'}
    assert PRIVILEGES[('runner', 'TABLE', TARGET, 'copied')] == {
        'SELECT', 'INSERT'}
    assert PRIVILEGES[('runner', 'SCHEMA', '', STAGE)] == {'USAGE'}
    assert PRIVILEGES[('verifier', 'SCHEMA', '', STAGE)] == {'USAGE'}
    assert ('fencer', 'SCHEMA', '', STAGE) not in PRIVILEGES
    assert all(schema != STAGE for schema, _ in TABLE_DDL)
    assert ('runner', 'TABLE', RUNTIME, 'fenced_runs') in PRIVILEGES
    assert 'INSERT' not in PRIVILEGES[('runner', 'TABLE', RUNTIME, 'fenced_runs')]
    assert ('fencer', 'SCHEMA', '', TARGET) not in PRIVILEGES
    assert ('fencer', 'TABLE', TARGET, 'copied') not in PRIVILEGES
    assert ('verifier', 'TABLE', RUNTIME, 'write_guard') not in PRIVILEGES
    assert all(kind in {'SCHEMA', 'TABLE'} and
               rights <= {'USAGE', 'SELECT', 'INSERT', 'UPDATE'}
               for (_, kind, _, _), rights in PRIVILEGES.items())
    print('P4 runtime schema and grants contract PASS')


if __name__ == '__main__':
    run()
