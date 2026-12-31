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
    env.pop("GITHUB_ACTIONS", None)  # This fixture models a GitLab detached checkout.
    return subprocess.run([sys.executable, str(SCRIPT)], check=False, cwd=tmp_path, env=env, text=True, capture_output=True)


def test_ci_commit_accepts_exact_detached_sha(tmp_path: Path) -> None:
    assert run_verifier(tmp_path, SHA).returncode == 0


def test_ci_commit_rejects_different_sha(tmp_path: Path) -> None:
    assert run_verifier(tmp_path, "b" * 40).returncode != 0


def test_github_verifier_binds_repository_and_checked_out_sha() -> None:
    root = SCRIPT.parents[1]
    if not (root / ".git").exists():
        # The Docker test context contains only backend/.
        return
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    env = os.environ | {
        "GITHUB_ACTIONS": "true", "GITHUB_SHA": head, "CI_COMMIT_SHA": head,
        "GITHUB_REPOSITORY": "kewinall/etl-ai-platform",
    }
    for override in ({}, {"GITHUB_SHA": "0" * 40}, {"CI_COMMIT_SHA": ""}, {"GITHUB_REPOSITORY": "other/repo"}):
        result = subprocess.run([sys.executable, str(SCRIPT)], check=False, cwd=root, env=env | override, capture_output=True)
        assert (result.returncode == 0) == (not override)
