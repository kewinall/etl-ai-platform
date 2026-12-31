"""Run the real shell driver with a synthetic Docker command."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_images.sh"


@unittest.skipUnless(SCRIPT.is_file(), "backend-only container")
class ImageExport(unittest.TestCase):
    def test_export_and_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            docker = root / "docker"
            docker.write_text("""#!/bin/sh
case "$1" in
image)
    echo "$3" >> "$TMPDIR/events"
    if [ "$3" = good ]; then printf ok; exit 0; fi
    printf %s "$PAYLOAD"
    exit "$EXPORT"
    ;;
run)
    cat >/dev/null
    echo scan >> "$TMPDIR/events"
    exit "$SCAN"
    ;;
*) exit 99;;
esac
""")
            docker.chmod(0o700)
            events = root / "events"
            for export, scan, payload in (
                (0, 0, "ok"),
                (0, 1, "ok"),
                (42, 0, ""),
                (42, 0, "partial"),
                (42, 1, "partial"),
                (0, 0, ""),
                (0, 0, "retry"),
            ):
                with self.subTest(export=export, scan=scan, payload=payload):
                    events.write_text("")
                    env = {
                        "PATH": directory + os.pathsep + os.defpath,
                        "TMPDIR": directory,
                        "EXPORT": str(export),
                        "SCAN": str(scan),
                        "PAYLOAD": payload,
                        "GITHUB_ACTIONS": "true",
                    }
                    result = subprocess.run(
                        ["sh", str(SCRIPT), "first", "good"],
                        check=False,
                        env=env,
                        capture_output=True,
                        timeout=10,
                    )
                    valid = export == 0 and bool(payload)
                    self.assertEqual(
                        result.returncode, int(not valid or scan != 0), result.stderr
                    )
                    expected = (
                        ["first"] + (["scan"] if valid else []) + ["good", "scan"]
                    )
                    self.assertEqual(events.read_text().splitlines(), expected)
                    self.assertEqual(set(root.iterdir()), {docker, events})
