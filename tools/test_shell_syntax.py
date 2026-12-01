"""Every tracked *.sh parses: `bash -n` on each, run with the tools' tests in ci.yml's changelog
job, beside its shellcheck step (context/process.md, the entry on shellcheck)."""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Without the caller's GIT_DIR or GIT_COMMON_DIR (a runner's placement sets the latter), so git
# lists this checkout's files.
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


@unittest.skipIf(shutil.which("git") is None, "needs git")
class ShellSyntax(unittest.TestCase):
    def test_every_tracked_shell_script_parses(self) -> None:
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--", "*.sh"],
            cwd=ROOT,
            env=ENV,
            capture_output=True,
            check=True,
        ).stdout.decode()
        scripts = [name for name in listed.split("\0") if name]
        self.assertIn("tools/pr.sh", scripts)  # the listing found the scripts at all
        for name in scripts:
            with self.subTest(script=name):
                done = subprocess.run(
                    ["bash", "-n", name], cwd=ROOT, capture_output=True, text=True
                )
                self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
