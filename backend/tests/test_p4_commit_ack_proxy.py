import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from p4_commit_ack_proxy import commit_command


def test_commit_ack_proxy_arms_only_on_commit_statement():
    assert not commit_command(b'SET AUTOCOMMIT OFF')
    assert not commit_command(b'ConnectionAutoCommit=false')
    assert commit_command(b'\x00COMMIT\x00')
    assert commit_command(b'commit;')
