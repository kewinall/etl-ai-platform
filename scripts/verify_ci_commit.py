"""Fail CI when its checkout is not the exact GitLab pipeline commit."""

from __future__ import annotations

import os
from pathlib import Path


def main() -> None:
    head = Path(".git/HEAD").read_text().strip()
    if head.startswith("ref:"):
        raise SystemExit("CI checkout must use a detached commit")
    ci_sha = os.environ.get("CI_COMMIT_SHA", "")
    if not ci_sha or head != ci_sha:
        raise SystemExit("CI checkout SHA does not match CI_COMMIT_SHA")
    project_path = os.environ.get("CI_PROJECT_PATH", "")
    if not project_path.endswith("/etl-ai-platform"):
        raise SystemExit("CI project path is not the ETL AI source repository")
    print(f"GitLab source commit verified: {head}")


if __name__ == "__main__":
    main()
