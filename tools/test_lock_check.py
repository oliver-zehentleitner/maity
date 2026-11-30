"""tools/lock_check.py: the one lock-check recipe of hub/, cli/, web/ and tools/. A lock that
follows its inputs passes; a stale pin, a hash edited by hand or a failing compile fails; a backend
pin that differs between [build-system], the .in file and the extra fails, as does a source that
lacks one unconditional exact pin of the backend. uv is a stand-in here
that compiles the way uv does for these tests: hashes it is given are kept, the rest are made."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parent / "lock_check.py"

# A stand-in for `uv pip compile IN [-c C] -o OUT`: OUT gets one entry per `name==version` line of
# IN, with a hash made from the line, except that a hash OUT already names for the entry is kept,
# as uv keeps the hashes it is given. Each -c file must exist; seen.txt records whether OUT had
# hash lines when the compile started and whether each -c file had its own.
FAKE_UV = textwrap.dedent(
    """\
    import hashlib, pathlib, re, sys
    args = sys.argv[1:]
    out = pathlib.Path(args[args.index("-o") + 1])
    source = pathlib.Path(args[0])
    constraints = [pathlib.Path(args[i + 1]) for i, a in enumerate(args) if a == "-c"]
    given = {}
    if out.exists():
        text = out.read_text()
        for name, hashes in re.findall(r"^(\\S+==\\S+) \\\\\\n((?: +--hash=\\S+.*\\n)+)", text, re.M):
            given[name] = hashes
    seen = [f"out-had-hashes={'--hash=' in (out.read_text() if out.exists() else '')}"]
    for c in constraints:
        seen.append(f"constraint {c} hashes={'--hash=' in c.read_text()}")
    pathlib.Path(__file__).with_name("seen.txt").write_text("\\n".join(seen) + "\\n")
    lines = ["# made by the stand-in"]
    for line in source.read_text().splitlines():
        if "==" not in line or line.startswith("#"):
            continue
        made = "    --hash=sha256:" + hashlib.sha256(line.encode()).hexdigest() + "\\n"
        lines.append(line + " \\\\\\n" + given.get(line, made).rstrip("\\n"))
        lines.append(f"    # via -r {source}")
    out.write_text("\\n".join(lines) + "\\n")
    """
)


def compiled(pins: list[str], source: str = "requirements/x.in") -> str:
    """What the stand-in makes for `pins`, hashes included: the lock as committed."""
    lines = ["# made by the stand-in"]
    for line in pins:
        digest = hashlib.sha256(line.encode()).hexdigest()
        lines += [f"{line} \\", f"    --hash=sha256:{digest}", f"    # via -r {source}"]
    return "\n".join(lines) + "\n"


class LockCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "tools").mkdir()
        shutil.copy(SCRIPT, self.root / "tools" / "lock_check.py")
        self.fake = self.root / "tools" / "fake_uv.py"
        self.fake.write_text(FAKE_UV)
        self.pkg = self.root / "pkg"
        (self.pkg / "requirements").mkdir(parents=True)
        (self.pkg / "requirements" / "x.in").write_text("# inputs\nalpha==1.0\nbeta==2.0\n")
        (self.pkg / "requirements" / "x.txt").write_text(compiled(["alpha==1.0", "beta==2.0"]))

    def run_locks(self, *files: str, command: list[str] | None = None, cwd: Path | None = None):
        if command is None:
            command = [
                sys.executable, str(self.fake), "requirements/x.in", "-o", "requirements/x.txt"
            ]
        script = self.root / "tools" / "lock_check.py"
        return subprocess.run(
            [sys.executable, str(script), "locks", *files, "--", *command],
            cwd=cwd or self.pkg,
            capture_output=True,
            text=True,
        )

    def test_a_lock_that_follows_its_inputs_passes(self) -> None:
        done = self.run_locks("--copy", "requirements/x.in", "--lock", "requirements/x.txt")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout, "")
        # The compile saw the lock without its hashes.
        self.assertIn("out-had-hashes=False", (self.root / "tools" / "seen.txt").read_text())

    def test_a_stale_pin_fails_with_the_diff(self) -> None:
        (self.pkg / "requirements" / "x.in").write_text("alpha==1.1\nbeta==2.0\n")
        done = self.run_locks("--copy", "requirements/x.in", "--lock", "requirements/x.txt")
        self.assertEqual(done.returncode, 1)
        self.assertIn("--- requirements/x.txt", done.stdout)
        self.assertIn("-alpha==1.0 \\", done.stdout)
        self.assertIn("+alpha==1.1 \\", done.stdout)

    def test_a_hash_edited_by_hand_fails(self) -> None:
        """uv keeps the hashes it is given, so only dropping them first catches this."""
        lock = self.pkg / "requirements" / "x.txt"
        good = hashlib.sha256(b"alpha==1.0").hexdigest()
        lock.write_text(lock.read_text().replace(good, "0" * 64))
        done = self.run_locks("--copy", "requirements/x.in", "--lock", "requirements/x.txt")
        self.assertEqual(done.returncode, 1)
        self.assertIn("-    --hash=sha256:" + "0" * 64, done.stdout)
        self.assertIn("+    --hash=sha256:" + good, done.stdout)

    def test_hash_lines_are_dropped_as_the_old_sed_dropped_them(self) -> None:
        if shutil.which("sed") is None:
            self.skipTest("needs sed")
        sample = (
            "# header \\\n"
            "alpha==1.0 \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb\n    # via x\n"
            "gamma==3 ; python_version < '3.12' \\\n  --hash=sha256:cc\n"
            "--hash=sha256:dd\n"
            "tail \\"
        ).encode()
        sed = subprocess.run(
            ["sed", "-e", "/^ *--hash=/d", "-e", "s/ \\\\$//"],
            input=sample,
            capture_output=True,
            check=True,
        ).stdout
        sys.path.insert(0, str(SCRIPT.parent))
        self.addCleanup(sys.path.remove, str(SCRIPT.parent))
        import lock_check

        self.assertEqual(lock_check.strip_hashes(sample), sed)

    def test_a_file_outside_the_package_keeps_its_path_and_its_hashes(self) -> None:
        """A constraint such as ../hub/requirements/dev.txt is copied as it is, to the same
        relative place, so the lock's `-c ../hub/...` comments come out the same."""
        hub = self.root / "hub" / "requirements"
        hub.mkdir(parents=True)
        (hub / "c.txt").write_text(compiled(["alpha==1.0"]))
        command = [
            sys.executable, str(self.fake), "requirements/x.in",
            "-c", "../hub/requirements/c.txt", "-o", "requirements/x.txt",
        ]
        done = self.run_locks(
            "--copy", "requirements/x.in", "../hub/requirements/c.txt",
            "--lock", "requirements/x.txt", command=command,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        seen = (self.root / "tools" / "seen.txt").read_text()
        self.assertIn("constraint ../hub/requirements/c.txt hashes=True", seen)

    def test_a_failing_compile_fails_the_check_with_its_code(self) -> None:
        done = self.run_locks(
            "--copy", "requirements/x.in", "--lock", "requirements/x.txt",
            command=[sys.executable, "-c", "raise SystemExit(7)"],
        )
        self.assertEqual(done.returncode, 7)

    def test_a_file_outside_the_repository_is_refused(self) -> None:
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "o.txt").write_text("x\n")
        done = self.run_locks("--copy", str(outside / "o.txt"), "--lock", "requirements/x.txt")
        self.assertEqual(done.returncode, 1)
        self.assertIn("is outside the repository", done.stderr)


class PinsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def pins(self, requires: str, in_pin: str, extra: str | None = None):
        dev = f'\n[project.optional-dependencies]\ndev = ["ruff", {extra}]\n' if extra else ""
        (self.dir / "pyproject.toml").write_text(
            f'[build-system]\nrequires = [{requires}]\n\n[project]\nname = "x"\n{dev}'
        )
        (self.dir / "build.in").write_text(f"# the backend\n{in_pin}\neditables\n")
        args = ["pins", "hatchling", "pyproject.toml", "build.in"]
        if extra:
            args += ["--extra", "dev"]
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args], cwd=self.dir, capture_output=True, text=True
        )

    def test_the_same_exact_pin_passes(self) -> None:
        self.assertEqual(self.pins('"hatchling==1.32.4"', "hatchling==1.32.4").returncode, 0)
        done = self.pins('"hatchling==1.32.4"', "hatchling==1.32.4", extra='"hatchling==1.32.4"')
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_different_pin_fails_naming_both(self) -> None:
        done = self.pins('"hatchling==1.32.3"', "hatchling==1.32.4")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(
            done.stderr.strip(),
            "lock-check: [build-system] requires ['hatchling==1.32.3'], build.in pins"
            " ['hatchling==1.32.4']",
        )

    def test_a_floor_is_no_pin(self) -> None:
        done = self.pins('"hatchling>=1.25"', "hatchling>=1.25")
        self.assertEqual(done.returncode, 1)
        self.assertIn("build.in has 'hatchling>=1.25', not an exact pin", done.stderr)

    def test_a_trailing_comment_in_the_in_file_passes(self) -> None:
        done = self.pins('"hatchling==1.32.4"', "hatchling==1.32.4  # the release's backend")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_wildcard_in_both_files_fails(self) -> None:
        """==1.* in both would let an isolated build pick a later 1.x than the release."""
        done = self.pins('"hatchling==1.*"', "hatchling==1.*")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(
            done.stderr.strip().splitlines(),
            [
                "lock-check: [build-system] requires has 'hatchling==1.*', not an exact pin"
                " hatchling==VERSION (no wildcard, marker, extras or second specifier)",
                "lock-check: build.in has 'hatchling==1.*', not an exact pin"
                " hatchling==VERSION (no wildcard, marker, extras or second specifier)",
            ],
        )

    def test_no_pin_in_either_file_fails(self) -> None:
        done = self.pins("", "")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(
            done.stderr.strip().splitlines(),
            [
                "lock-check: [build-system] requires has 0 entries for hatchling [], not one",
                "lock-check: build.in has 0 entries for hatchling [], not one",
            ],
        )

    def test_a_marker_after_the_pin_in_the_in_file_fails(self) -> None:
        done = self.pins('"hatchling==1.32.4"', "hatchling==1.32.4 ; python_version>='3'")
        self.assertEqual(done.returncode, 1)
        self.assertIn(
            "build.in has \"hatchling==1.32.4 ; python_version>='3'\", not an exact pin",
            done.stderr,
        )

    def test_a_marker_after_the_pin_in_pyproject_fails(self) -> None:
        marked = "hatchling==1.32.4;python_version>='3'"
        done = self.pins(f'"{marked}"', marked)
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"[build-system] requires has {marked!r}, not an exact pin", done.stderr)
        done = self.pins('"hatchling==1.32.4"', "hatchling==1.32.4", extra=f'"{marked}"')
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"the dev extra has {marked!r}, not an exact pin", done.stderr)

    def test_two_entries_in_one_source_fail(self) -> None:
        done = self.pins(
            '"hatchling==1.32.4", "hatchling==1.32.4"', "hatchling==1.32.4\nhatchling==1.32.4"
        )
        self.assertEqual(done.returncode, 1)
        self.assertIn(
            "[build-system] requires has 2 entries for hatchling"
            " ['hatchling==1.32.4', 'hatchling==1.32.4'], not one",
            done.stderr,
        )
        self.assertIn("build.in has 2 entries for hatchling", done.stderr)

    def test_an_entry_is_found_by_its_normalized_name(self) -> None:
        """Hatchling and hatchling are one project, so a second spelling is a second entry."""
        done = self.pins('"hatchling==1.32.4"', "hatchling==1.32.4\nHatchling==1.32.3")
        self.assertEqual(done.returncode, 1)
        self.assertIn("build.in has 2 entries for hatchling", done.stderr)

    def test_another_build_requirement_fails(self) -> None:
        """[build-system] holds only the backend; editables there would resolve unpinned."""
        done = self.pins('"hatchling==1.32.4", "editables"', "hatchling==1.32.4")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(
            done.stderr.strip(),
            "lock-check: [build-system] requires lists ['editables'] besides hatchling;"
            " it holds only the pinned backend",
        )

    def test_a_second_specifier_fails(self) -> None:
        done = self.pins('"hatchling==1.32.4,<2"', "hatchling==1.32.4,<2")
        self.assertEqual(done.returncode, 1)
        self.assertIn("build.in has 'hatchling==1.32.4,<2', not an exact pin", done.stderr)

    def test_the_extra_must_pin_the_same(self) -> None:
        done = self.pins('"hatchling==1.32.4"', "hatchling==1.32.4", extra='"hatchling==1.32.3"')
        self.assertEqual(done.returncode, 1)
        self.assertEqual(
            done.stderr.strip(),
            "lock-check: [build-system] requires ['hatchling==1.32.4'], the dev extra"
            " ['hatchling==1.32.3'], build.in pins ['hatchling==1.32.4']",
        )


if __name__ == "__main__":
    unittest.main()
