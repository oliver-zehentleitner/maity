"""`make -C hub tools-env TOOLS_ENV=<dir>` never clears a directory that is not an environment.

The target runs `python -m venv --clear`, which deletes whatever the directory holds. Its guard
(_tools-env-guard in hub/Makefile) refuses a TOOLS_ENV that exists, is not empty and has no
pyvenv.cfg, before anything is touched. The refusal runs the real target; the cases that go on
(a new path, an empty directory, an earlier environment) run the guard alone, since the target
itself would install from PyPI.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAKE = shutil.which("make")


def make(target: str, tools_env: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [MAKE or "make", "--no-print-directory", "-C", str(ROOT / "hub"), target, f"TOOLS_ENV={tools_env}"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@unittest.skipIf(MAKE is None or os.name == "nt", "needs make and a POSIX shell")
class ToolsEnv(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)

    def test_a_directory_that_is_not_an_environment_is_refused_and_kept(self):
        workspace = self.scratch / "workspace"
        workspace.mkdir()
        marker = workspace / "marker.txt"
        marker.write_text("keep me\n", encoding="utf-8")
        result = make("tools-env", workspace)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("not a virtual environment", result.stderr)
        self.assertIn("refusing to clear it", result.stderr)
        self.assertNotIn("-m venv", result.stdout)  # the venv line never ran
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep me\n")
        self.assertEqual(sorted(p.name for p in workspace.iterdir()), ["marker.txt"])

    def test_a_file_in_place_of_the_directory_is_refused_and_kept(self):
        target = self.scratch / "out.txt"
        target.write_text("data\n", encoding="utf-8")
        result = make("tools-env", target)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(target.read_text(encoding="utf-8"), "data\n")

    def test_a_new_path_an_empty_directory_and_an_environment_go_on(self):
        new = self.scratch / "new"
        empty = self.scratch / "empty"
        empty.mkdir()
        env = self.scratch / "env"
        (env / "bin").mkdir(parents=True)
        (env / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
        for path in (new, empty, env):
            with self.subTest(path=path.name):
                result = make("_tools-env-guard", path)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
        self.assertFalse(new.exists())  # the guard creates nothing
        self.assertTrue((env / "pyvenv.cfg").is_file())

    def test_a_path_with_a_space_is_quoted(self):
        spaced = self.scratch / "a dir"
        spaced.mkdir()
        (spaced / "marker").write_text("x", encoding="utf-8")
        self.assertNotEqual(make("tools-env", spaced).returncode, 0)
        self.assertTrue((spaced / "marker").is_file())
        self.assertEqual(make("_tools-env-guard", self.scratch / "a new dir").returncode, 0)


if __name__ == "__main__":
    unittest.main()
