"""Exercise the actual Linux sandbox dispatch in an extracted Turnhop package."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(
    sys.platform == "linux" and os.environ.get("TURNHOP_TEST_PACKAGE"),
    "requires an extracted Linux Turnhop package",
)
class TurnhopSandboxTest(unittest.TestCase):
    def test_both_consumers_require_the_original_helper(self) -> None:
        package = Path(os.environ["TURNHOP_TEST_PACKAGE"]).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bin").mkdir()
            (root / "codex-resources").mkdir()
            shutil.copy(package / "codex-package.json", root)
            helper = root / "codex-resources/bwrap"
            shutil.copy(package / "codex-resources/bwrap", helper)
            names = ("turnhop", "codex-exec-server")
            for name in names:
                executable = root / "bin" / name
                shutil.copy(package / "bin" / name, executable)
                with self.subTest(binary=name, modified=False):
                    result = run_sandbox(root, executable)
                    self.assertEqual(result.returncode, 0, result.stderr)

            # Only the disposable copy of the helper changes.
            helper.chmod(0o755)
            with helper.open("ab") as stream:
                stream.write(b"\0")
            for name in names:
                with self.subTest(binary=name, modified=True):
                    result = run_sandbox(root, root / "bin" / name)
                    self.assertEqual(result.returncode, 8, result.stderr)
                    self.assertIn("bundled bubblewrap digest mismatch", result.stderr)


def run_sandbox(root: Path, executable: Path) -> subprocess.CompletedProcess:
    profile = {
        "type": "managed",
        "file_system": {
            "type": "restricted",
            "entries": [
                {
                    "path": {"type": "special", "value": {"kind": "root"}},
                    "access": "read",
                }
            ],
        },
        "network": "restricted",
    }
    return subprocess.run(
        [
            "codex-linux-sandbox",
            "--sandbox-policy-cwd",
            str(root),
            "--permission-profile",
            json.dumps(profile),
            "--no-proc",
            "--",
            "/bin/true",
        ],
        executable=executable,
        cwd=root,
        env={"PATH": str(root), "HOME": str(root)},
        capture_output=True,
        text=True,
        timeout=30,
    )
