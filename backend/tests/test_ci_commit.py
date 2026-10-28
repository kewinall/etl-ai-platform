import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_ci_commit.py"
SHA = "a" * 40


def run_verifier(tmp_path: Path, ci_sha: str) -> subprocess.CompletedProcess[str]:
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text(SHA + "\n")
    env = os.environ | {"CI_COMMIT_SHA": ci_sha, "CI_PROJECT_PATH": "root/etl-ai-platform"}
    return subprocess.run([sys.executable, str(SCRIPT)], check=False, cwd=tmp_path, env=env, text=True, capture_output=True)


def test_ci_commit_accepts_exact_detached_sha(tmp_path: Path) -> None:
    assert run_verifier(tmp_path, SHA).returncode == 0


def test_ci_commit_rejects_different_sha(tmp_path: Path) -> None:
    assert run_verifier(tmp_path, "b" * 40).returncode != 0
