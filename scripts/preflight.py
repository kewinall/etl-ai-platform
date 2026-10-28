"""Read-only host gate before creating any trial service."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRIAL_IP = "192.168.88.150"
TRIAL_PORT = 18443


def available_memory_bytes() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    raise RuntimeError("MemAvailable unavailable")


def main() -> None:
    failures: list[str] = []
    available_mem = available_memory_bytes()
    available_disk = shutil.disk_usage(ROOT).free
    new_memory = float(os.environ.get("ETL_AI_ADDITIONAL_MEMORY_GIB", "4")) * 1024**3
    if new_memory < 0 or available_mem - new_memory < 3 * 1024**3:
        failures.append("projected memory available after new services below 3 GiB")
    if available_disk < 20 * 1024**3:
        failures.append("disk available below 20 GiB")
    with socket.socket() as sock:
        try:
            sock.bind((TRIAL_IP, TRIAL_PORT))
        except OSError as error:
            failures.append(f"trial address/port unavailable: {error}")
    secret = ROOT / ".secrets" / "db_password"
    if secret.exists() and (secret.stat().st_mode & 0o077):
        failures.append("db_password permissions must be 0600 or stricter")
    print(f"available_memory_gib={available_mem / 1024**3:.2f}")
    print(f"projected_memory_gib={(available_mem - new_memory) / 1024**3:.2f}")
    print(f"available_disk_gib={available_disk / 1024**3:.2f}")
    print(f"trial_endpoint={TRIAL_IP}:{TRIAL_PORT}")
    for label, args in [
        ("trial_containers", ["docker", "ps", "-a", "--filter", "label=com.docker.compose.project=etl-ai-trial", "--format", "json"]),
        ("trial_volumes", ["docker", "volume", "ls", "--filter", "name=etl-ai-trial", "--format", "{{.Name}}"]),
    ]:
        try:
            output = subprocess.check_output(args, text=True).strip()
            print(f"{label}={output or 'none'}")
        except (OSError, subprocess.CalledProcessError):
            failures.append(f"{label} inventory unavailable")
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        raise SystemExit(1)
    print("preflight PASS")


if __name__ == "__main__":
    main()
