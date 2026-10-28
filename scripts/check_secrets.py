"""Reject common secret files and private-key/token markers in tracked source."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_PATH = re.compile(r"(^|/)(\.env($|\.)|\.secrets(/|$)|id_(rsa|ed25519)$)")
FORBIDDEN_BYTES = re.compile(
    rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{30,}\b|\bglpat-[A-Za-z0-9_-]{20,}\b"
)


def main() -> None:
    if shutil.which("git"):
        tracked = [Path(raw.decode()) for raw in subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).split(b"\0") if raw]
    else:
        # GitLab's clean checkout contains only tracked files; the slim Python image has no git.
        excluded = {".git", ".secrets", ".venv", "node_modules", "dist", "__pycache__"}
        tracked = [path.relative_to(ROOT) for path in ROOT.rglob("*") if path.is_file() and not excluded.intersection(path.relative_to(ROOT).parts)]
    failures: list[str] = []
    for relative_path in tracked:
        relative = relative_path.as_posix()
        if FORBIDDEN_PATH.search(relative):
            failures.append(f"forbidden tracked path: {relative}")
            continue
        path = ROOT / relative
        if path.is_file() and FORBIDDEN_BYTES.search(path.read_bytes()):
            failures.append(f"possible secret marker: {relative}")
    if failures:
        raise SystemExit("\n".join(failures))
    print(f"secret scan PASS: {len(tracked)} source paths")


if __name__ == "__main__":
    main()
