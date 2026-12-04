"""tools/overlap.sh: the open pull requests that change a branch's files, decided by git's exit
code in any locale, with a conflict that already exists against main named and not counted, and
never exit 0 from a check that did not run."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).parent / "overlap.sh"
LOCALES = {
    "de": {"LANGUAGE": "de", "LANG": "de_DE.UTF-8", "LC_ALL": "de_DE.UTF-8"},
    "en": {"LANGUAGE": "en", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
}
# Laid over "en" for a run in the C locale, where bash reads a name beyond ASCII byte by byte.
C_LOCALE = {"LANG": "C", "LC_ALL": "C"}


def installed(name: str) -> bool:
    """Whether the machine has the locale: without it bash warns and git speaks English, so a
    run "in German" would test nothing German."""
    probe = subprocess.run(
        ["bash", "-c", "true"], env={**os.environ, **LOCALES[name]}, capture_output=True, text=True
    )
    return "setlocale" not in probe.stderr


# UTF-8 locales whose collation may widen a bracket range such as `[0-9]` beyond ASCII in bash:
# the names tried first. Another machine may have none of them and still a locale that widens
# (de_CH.UTF-8 does), which is what the listing of installed locales is for.
RANGE_LOCALES = ("de_DE.UTF-8", "en_US.UTF-8", "de_AT.UTF-8")
UTF8_NAME = re.compile(r"\.utf-?8(@.*)?$", re.IGNORECASE)


def widens_ranges(name: str) -> bool:
    """Whether the locale is installed and bash's `[0-9]` takes an Arabic-Indic digit in it: a
    range check would let a byte beyond ASCII through there."""
    probe = subprocess.run(
        ["bash", "-c", '[[ $1 =~ ^[0-9]$ ]]', "probe", "١"],
        env={**os.environ, "LANG": name, "LC_ALL": name},
        capture_output=True,
        text=True,
    )
    return "setlocale" not in probe.stderr and probe.returncode == 0


def installed_utf8_locales() -> list[str]:
    """The UTF-8 locales `locale -a` lists, as it spells them (`de_AT.utf8`, `de_CH.UTF-8`), in
    its order, whatever its exit code (every name is probed before use); none where the command
    is missing or prints nothing of the kind."""
    try:
        listing = subprocess.run(["locale", "-a"], capture_output=True)
    except OSError:
        return []
    names = listing.stdout.decode("utf-8", errors="replace").split()
    return [name for name in names if UTF8_NAME.search(name)]


def range_widening_locales(
    named: Sequence[str] = RANGE_LOCALES,
    installed_names: Callable[[], Iterable[str]] = installed_utf8_locales,
    widens: Callable[[str], bool] = widens_ranges,
) -> list[str]:
    """The locales to run a range-widening check in: the named ones that qualify (`widens`), else
    the first installed UTF-8 locale that does, else none. The installed ones are listed and
    probed only when no named one qualifies, and one is enough: the tests do not run in every
    locale a machine has."""
    found = [name for name in named if widens(name)]
    if found:
        return found
    for name in installed_names():
        if name not in named and widens(name):
            return [name]
    return []


def row_locales() -> tuple[list[tuple[str, dict[str, str]]], list[str]]:
    """The locales a row check runs in, each a label and the variables laid over "en": C, C.UTF-8
    and the range-widening locales chosen by `range_widening_locales()` (the named ones that
    qualify, else the first installed UTF-8 locale that does); those last ones by name as well,
    so a test can say that none was there."""
    widening = range_widening_locales()
    locales: list[tuple[str, dict[str, str]]] = [("C", C_LOCALE), ("C.UTF-8", {})]
    locales += [(name, {"LANG": name, "LC_ALL": name}) for name in widening]
    return locales, widening


# A stand-in for gh: `gh api` of origin's repository, answering GitHub's REST list of open pull
# requests from prs.json next to it, 100 to a page, every page with --paginate, the first alone
# without; `head_repo` is the pull request's head repository (default origin's, None for a deleted
# fork). The --jq filter must be exactly the script's; the stand-in does not run it (the machine
# may have no jq) but prints the lines it gives for such an answer. An entry `{"fail_page": n}`
# makes page n fail after the pages before it. The list changes as GitHub's does under offset
# paging: `{"close": n, "at": [r, p]}` closes pull request n and `{"open": pr, "at": [r, p]}` opens
# pr as the newest (first) right before page p of read r (calls.txt counts the reads), and a page
# has a next one when the list is longer than the pages so far at the time it is served.
# `{"reverse": r}` serves read r in the reverse order, the same pull requests each once.
FAKE_GH = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json, os, pathlib, sys
    here = pathlib.Path(__file__).parent
    prs = json.loads((here / "prs.json").read_text())
    repo = (here / "repo.txt").read_text().strip()
    args = sys.argv[1:]
    with open(here / "argv.txt", "a") as seen:
        seen.write(" ".join(args) + "\\n")
    if args[:1] != ["api"]:
        sys.exit(3)
    args = args[1:]
    # The server asked: --hostname, else GH_HOST, else github.com. Another server than the one
    # in host.txt has a repository of the same name without open pull requests.
    host = os.environ.get("GH_HOST", "github.com")
    if "--hostname" in args:
        i = args.index("--hostname")
        host = args[i + 1]
        del args[i : i + 2]
    if host != (here / "host.txt").read_text().strip():
        sys.exit(0)
    paginate = "--paginate" in args
    jq = args[args.index("--jq") + 1]
    paths = [a for i, a in enumerate(args) if not a.startswith("-") and args[i - 1] != "--jq"]
    if paths != [f"repos/{repo}/pulls?state=open&per_page=100"]:
        sys.exit(4)
    if jq != (
        r'.[] | "\\(.number) \\(.head.sha) \\(.head.repo.full_name != .base.repo.full_name)'
        r' \\(.head.ref)"'
    ):
        sys.exit(5)
    calls = here / "calls.txt"
    read = len(calls.read_text().splitlines()) + 1 if calls.exists() else 1
    calls.write_text("call\\n" * read)
    fail = next((p["fail_page"] for p in prs if "fail_page" in p), None)
    events = [p for p in prs if "at" in p]
    reverse = {p["reverse"] for p in prs if "reverse" in p}
    prs = [p for p in prs if "fail_page" not in p and "at" not in p and "reverse" not in p]
    if read in reverse:
        prs.reverse()
    def state(when):
        now = list(prs)
        for event in events:
            if tuple(event["at"]) > when:
                continue
            if "close" in event:
                now = [p for p in now if p["number"] != event["close"]]
            else:
                now.insert(0, event["open"])
        return now
    number = 0
    while True:
        number += 1
        if number == fail:
            print("gh: HTTP 502", file=sys.stderr)
            sys.exit(1)
        now = state((read, number))
        page = now[(number - 1) * 100 : number * 100]
        for pr in page:
            # head.repo.full_name: a fork's, origin's own, or null for a deleted fork.
            head_repo = pr.get("head_repo", repo)
            print(pr["number"], pr["head"], str(head_repo != repo).lower(), pr["name"])
        if not paginate or len(now) <= number * 100:
            break
    """
)


def lines(*rows: str) -> str:
    return "".join(f"{row}\n" for row in rows)


BASE = {
    "a.txt": lines("a1", "a2", "a3", "a4", "a5", "a6", "a7", "a8"),
    "b.txt": lines("b1"),
    "c.txt": lines("c1"),
}


@unittest.skipIf(shutil.which("git") is None, "needs git")
class OverlapTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.origin = self.tmp / "origin.git"
        self.clone = self.tmp / "clone"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        gh = self.bin / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        self.env = {
            # Without the caller's GIT_DIR or GIT_COMMON_DIR (a runner's placement sets the
            # latter): git here works on the test's own repositories.
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "MAITY_OVERLAP_NO_FETCH": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.org",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.org",
        }
        self.git("init", "-q", "--bare", "-b", "main", str(self.origin), cwd=self.tmp)
        self.git("clone", "-q", str(self.origin), str(self.clone), cwd=self.tmp)
        # origin as GitHub names it, served from the bare repository here.
        self.set_origin("https://github.com/acme/widgets.git")
        (self.bin / "repo.txt").write_text("acme/widgets")
        (self.bin / "host.txt").write_text("github.com")
        self.git("checkout", "-q", "-b", "main")
        self.base = self.commit(BASE, "base")
        self.git("push", "-q", "origin", "main")

    def set_origin(self, url: str) -> None:
        self.git("config", "remote.origin.url", url)
        self.git("config", "--add", f"url.{self.origin}.insteadOf", url)

    def git(self, *args: str, cwd: Path | None = None) -> str:
        done = subprocess.run(
            ["git", *args],
            cwd=cwd or self.clone,
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    def commit(self, files: dict[str, str], message: str) -> str:
        for name, text in files.items():
            (self.clone / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def edit(self, name: str, row: int, text: str, source: dict[str, str] = BASE) -> dict[str, str]:
        rows = source[name].splitlines()
        rows[row] = text
        return {name: lines(*rows)}

    def pull_request(self, number: int, start: str, files: dict[str, str]) -> dict[str, object]:
        """A pull request's head as origin serves it (`refs/pull/N/head`), from `start`."""
        self.git("checkout", "-q", "--detach", start)
        head = self.commit(files, f"pr {number}")
        self.git("push", "-q", "origin", f"{head}:refs/pull/{number}/head")
        return {"number": number, "head": head, "name": f"pr-{number}"}

    def run_check(
        self,
        prs: list[dict[str, object]],
        locale: str,
        branch: str = "mine",
        extra: dict[str, str] | None = None,
        args: tuple[str, ...] = (),
        timeout: float | None = None,
    ):
        if not installed(locale):
            self.skipTest(f"locale {LOCALES[locale]['LC_ALL']} is not installed")
        (self.bin / "prs.json").write_text(json.dumps(prs))
        (self.bin / "calls.txt").unlink(missing_ok=True)
        return subprocess.run(
            ["bash", str(SCRIPT), *args, *([branch] if branch else [])],
            cwd=self.clone,
            stdin=subprocess.DEVNULL,
            env={**self.env, **LOCALES[locale], **(extra or {})},
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def scenario(self) -> list[dict[str, object]]:
        """mine edits a.txt row 1 and c.txt. #7 edits the same row of a.txt (a conflict mine
        adds), #8 only b.txt (no shared file), #9 another row of a.txt (clean). #10 changes
        a.txt row 7 and c.txt, and main changed c.txt after #10 started: #10 already conflicts
        with main in c.txt, mine changes nothing of that."""
        prs = [
            self.pull_request(7, self.base, self.edit("a.txt", 1, "seven")),
            self.pull_request(8, self.base, {"b.txt": lines("eight")}),
            self.pull_request(9, self.base, self.edit("a.txt", 5, "nine")),
            self.pull_request(
                10, self.base, {**self.edit("a.txt", 7, "ten"), "c.txt": lines("ten")}
            ),
        ]
        self.git("checkout", "-q", "main")
        moved = self.commit({"c.txt": lines("main")}, "main moves")
        self.git("push", "-q", "origin", "main")
        self.git("fetch", "-q", "origin")
        self.git("checkout", "-q", "-b", "mine", moved)
        self.commit(self.edit("a.txt", 1, "mine"), "mine")
        return prs

    def test_a_conflict_is_found_by_exit_code_in_german_and_english(self) -> None:
        prs = self.scenario()
        for locale in LOCALES:
            with self.subTest(locale=locale):
                got = self.run_check(prs, locale)
                self.assertEqual(got.returncode, 1, got.stderr)
                self.assertEqual(
                    got.stdout.splitlines(),
                    [
                        "#7 [a.txt]: CONFLICT in a.txt",
                        "#9 [a.txt]: clean",
                        "#10 [a.txt]: clean for this branch; conflicts with origin/main alone"
                        " in c.txt",
                    ],
                )
                self.assertNotIn("KONFLIKT", got.stdout)

    def test_no_conflict_the_branch_adds_exits_0_and_leaves_no_ref(self) -> None:
        prs = self.scenario()
        without_seven = [pr for pr in prs if pr["number"] != 7]
        for locale in LOCALES:
            with self.subTest(locale=locale):
                got = self.run_check(without_seven, locale)
                self.assertEqual(got.returncode, 0, got.stderr)
                self.assertIn("#9 [a.txt]: clean", got.stdout)
        self.assertEqual(self.git("for-each-ref", "refs/maity-overlap"), "")

    def test_the_branchs_own_pull_request_is_left_out(self) -> None:
        """By its head, and by its branch name while the pushed head is older than the branch."""
        self.scenario()
        pushed = self.git("rev-parse", "mine")
        self.git("push", "-q", "origin", f"{pushed}:refs/pull/11/head")
        self.commit(self.edit("a.txt", 2, "mine again"), "mine, not pushed")
        cases = {
            "head": {"number": 11, "head": self.git("rev-parse", "mine"), "name": "other"},
            "name": {"number": 11, "head": pushed, "name": "mine"},
        }
        for case, own in cases.items():
            with self.subTest(case=case):
                # Origin serves the head listed: every listed head is verified, the own included.
                self.git("push", "-q", "origin", f"+{own['head']}:refs/pull/11/head")
                got = self.run_check([own], "en")
                self.assertEqual(got.returncode, 0, got.stderr)
                self.assertEqual(
                    got.stdout.strip(), "overlap: no open pull request changes a file of mine"
                )

    def test_a_forks_branch_of_the_same_name_is_checked(self) -> None:
        """Another's pull request from a fork, or from a fork deleted since, on a branch named like
        mine: not left out as own."""
        prs = self.scenario()
        for head_repo in ("someone/widgets", None):
            with self.subTest(head_repo=head_repo):
                seven = {**prs[0], "name": "mine", "head_repo": head_repo}
                got = self.run_check([seven], "en")
                self.assertEqual(got.returncode, 1, got.stderr)
                self.assertEqual(got.stdout.splitlines(), ["#7 [a.txt]: CONFLICT in a.txt"])

    def failing(self, program: str, when: str, output: str = "") -> None:
        """`program` fails (exit 4, its input unread, `output` on stdout) when its arguments
        contain `when`, else runs."""
        real = shutil.which(program)
        fake = self.bin / program
        fake.write_text(
            textwrap.dedent(
                f"""\
                #!/usr/bin/env bash
                case " $* " in *{when}*) printf '%s' '{output}'; exit 4 ;; esac
                exec {real} "$@"
                """
            )
        )
        fake.chmod(0o755)

    def test_a_failing_step_between_git_and_the_answer_stops_the_check(self) -> None:
        """A helper that fails on the way from git's answer to the line, never an empty list read
        as "no file" or "clean": `sort` on the branch's files, `sed` on merge-tree's file list."""
        prs = self.scenario()
        for program, when in (("sort", "-u"), ("sed", "2,$p")):
            with self.subTest(program=program):
                self.failing(program, when)
                got = self.run_check(prs, "en")
                (self.bin / program).unlink()
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertNotIn("clean", got.stdout)

    def test_the_lists_are_compared_without_a_helper_that_could_fail_unseen(self) -> None:
        """The comparison of two lists runs in bash alone: a failing `tr` or `comm` (each once
        inside `<(...)`, outside pipefail) changes nothing, the conflict is still counted."""
        prs = self.scenario()
        expected = self.run_check(prs, "en")
        self.assertEqual(expected.returncode, 1, expected.stderr)
        for program in ("tr", "comm"):
            with self.subTest(program=program):
                self.failing(program, "")
                got = self.run_check(prs, "en")
                (self.bin / program).unlink()
                self.assertEqual((got.returncode, got.stdout), (1, expected.stdout))

    def test_a_pull_request_it_cannot_read_stops_the_check(self) -> None:
        """A head origin does not serve is an error (exit 2), never a "clean"."""
        self.scenario()
        missing = {"number": 12, "head": "0" * 40, "name": "pr-12"}
        got = self.run_check([missing], "en")
        self.assertEqual(got.returncode, 2)
        self.assertIn("fetching the heads of pull requests 12 failed", got.stderr)
        self.assertNotIn("clean", got.stdout)

    def test_a_head_origin_serves_other_than_gh_lists_stops_the_check(self) -> None:
        """gh may list another repository than origin, or the head moved after the list: the
        commit checked would be another change than the pull request listed. Exit 2."""
        prs = self.scenario()
        seven = next(pr for pr in prs if pr["number"] == 7)
        self.git("checkout", "-q", "--detach", self.base)
        other = self.commit({"b.txt": lines("other")}, "another change numbered 7")
        self.git("push", "-q", "origin", f"+{other}:refs/pull/7/head")
        self.git("checkout", "-q", "mine")
        got = self.run_check([seven], "en")
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn(
            f"pull request 7 is at {seven['head']} in gh's list but at {other} on origin",
            got.stderr,
        )
        self.assertEqual(got.stdout, "")

    def test_a_pull_request_without_common_history_stops_the_check(self) -> None:
        """Its files cannot be listed against main: exit 2, never a "clean" or "no file"."""
        self.scenario()
        self.git("checkout", "-q", "--orphan", "stranger")
        head = self.commit({"a.txt": lines("other")}, "unrelated")
        self.git("push", "-q", "origin", f"{head}:refs/pull/13/head")
        self.git("checkout", "-q", "mine")
        got = self.run_check([{"number": 13, "head": head, "name": "pr-13"}], "en")
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn("git diff", got.stderr)
        self.assertEqual(got.stdout, "")

    def test_a_branch_without_common_history_stops_the_check(self) -> None:
        """Its own files cannot be listed: exit 2, never "changes no file" (exit 0)."""
        prs = self.scenario()
        self.git("checkout", "-q", "--orphan", "stranger")
        self.commit({"a.txt": lines("other")}, "unrelated")
        for locale in LOCALES:
            with self.subTest(locale=locale):
                got = self.run_check(prs, locale, branch="stranger")
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertIn("git diff", got.stderr)
                self.assertEqual(got.stdout, "")

    def test_a_merge_git_cannot_compute_stops_the_check(self) -> None:
        """main joins two histories; the branch grows from one, the pull request from the other.
        Each has files against main, but the two share no history: merge-tree fails, exit 2."""
        self.git("checkout", "-q", "--orphan", "second")
        self.git("rm", "-q", "-rf", ".")
        root = self.commit({"z.txt": lines("z")}, "second root")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--allow-unrelated-histories", "-m", "join", root)
        self.git("push", "-q", "origin", "main")
        self.git("fetch", "-q", "origin")
        pr = self.pull_request(15, root, {"a.txt": lines("fifteen")})
        self.git("checkout", "-q", "-b", "mine", self.base)
        self.commit(self.edit("a.txt", 1, "mine"), "mine")
        got = self.run_check([pr], "en")
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn("git merge-tree", got.stderr)
        self.assertNotIn("clean", got.stdout)

    def many(self, prs: list[dict[str, object]], count: int = 250) -> list[dict[str, object]]:
        """`count` more open pull requests at main's base (changing nothing) ahead of `prs`; with
        250, these come on the third page of the list."""
        start = 1000 + getattr(self, "fillers", 0)
        self.fillers = start - 1000 + count
        numbers = range(start, start + count)
        refs = [f"+{self.base}:refs/pull/{n}/head" for n in numbers]
        self.git("push", "-q", "origin", *refs)
        filler = [{"number": n, "head": self.base, "name": f"pr-{n}"} for n in numbers]
        return [*filler, *prs]

    def reads(self) -> int:
        return len((self.bin / "calls.txt").read_text().splitlines())

    def test_every_page_of_open_pull_requests_is_read(self) -> None:
        """#7 is on the third page of the list and still checked; a list of more than one page is
        read twice, one of a single page once."""
        prs = self.scenario()
        got = self.run_check(self.many([prs[0]]), "en")
        self.assertEqual(got.returncode, 1, got.stderr)
        self.assertEqual(got.stdout.splitlines(), ["#7 [a.txt]: CONFLICT in a.txt"])
        self.assertEqual(self.reads(), 2)
        got = self.run_check([prs[0]], "en")
        self.assertEqual(got.returncode, 1, got.stderr)
        self.assertEqual(self.reads(), 1)

    def test_a_list_that_changes_while_it_is_read_stops_the_check(self) -> None:
        """Offset paging, as GitHub serves it. #7 conflicts, #9 does not; every case would end
        in 0 or miss #7 without the second read, its line-for-line comparison or the duplicate
        check: exit 2 instead."""
        prs = self.scenario()
        seven, nine = prs[0], prs[2]

        def filler(count: int) -> list[dict[str, object]]:
            return self.many([], count)

        cases = {
            # #9 closes after page 1 of the first read: #7 moves from page 2 onto page 1, unread.
            "skipped": [nine, *filler(99), seven, *filler(50), {"close": 9, "at": [1, 2]}],
            # The same with 101 open: the first read has exactly 100 lines.
            "skipped at 100": [nine, *filler(99), seven, {"close": 9, "at": [1, 2]}],
            # #7 opens after page 1 of the second read: page 2 repeats a pull request, #7 is in
            # neither read, and both name the same set.
            "opened while read": [*filler(150), {"open": seven, "at": [2, 2]}],
            "opened between reads": [*filler(150), {"open": seven, "at": [2, 1]}],
            "closed between reads": [nine, *filler(150), seven, {"close": 9, "at": [2, 1]}],
            # #7 opens, closes and opens again in step with both reads: the two reads are the
            # same line for line, each with a pull request twice and without #7.
            # The second read holds the same pull requests, each once, in another order: as
            # sets the reads are equal, as text they differ.
            "reordered between reads": [seven, *filler(150), {"reverse": 2}],
            "same churn in both reads": [
                *filler(150),
                {"open": seven, "at": [1, 2]},
                {"close": 7, "at": [2, 1]},
                {"open": seven, "at": [2, 2]},
            ],
        }
        for case, listed in cases.items():
            with self.subTest(case=case):
                got = self.run_check(listed, "en")
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertIn("changed while it was read; run again", got.stderr)
                self.assertEqual(got.stdout, "")

    def test_a_page_that_fails_stops_the_check(self) -> None:
        """The list ends at a failing page: exit 2, never a check of the pages before it alone."""
        prs = self.scenario()
        got = self.run_check([{"fail_page": 2}, *self.many([prs[0]])], "en")
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn("listing the open pull requests of acme/widgets on github.com failed", got.stderr)
        self.assertEqual(got.stdout, "")

    def test_a_list_of_another_shape_stops_the_check(self) -> None:
        """A line the list should not hold (a head that is no commit id, a branch name missing):
        exit 2, never fewer pull requests."""
        prs = self.scenario()
        for case, pr in (
            ("head", {**prs[0], "head": "null"}),
            ("short head", {**prs[0], "head": prs[0]["head"][:39]}),
            ("name", {**prs[0], "name": ""}),
        ):
            with self.subTest(case=case):
                got = self.run_check([pr], "en")
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertIn("unexpected line in the list of open pull requests", got.stderr)
                self.assertEqual(got.stdout, "")

    def test_the_repository_is_read_from_origins_url_in_each_form(self) -> None:
        """https with or without .git or a slash, ssh, and a proxy's path: each names acme/widgets
        (the stand-in answers nothing else). A URL without exactly an owner and a repository
        stops the check."""
        prs = self.scenario()
        for url in (
            "https://github.com/acme/widgets",
            "https://github.com/acme/widgets/",
            "git@github.com:acme/widgets.git",
            "ssh://git@github.com/acme/widgets.git",
            "http://local_proxy@127.0.0.1:9/git/acme/widgets",
        ):
            with self.subTest(url=url):
                self.set_origin(url)
                got = self.run_check([prs[0]], "en")
                self.assertEqual(got.returncode, 1, got.stderr)
                self.assertEqual(got.stdout.splitlines(), ["#7 [a.txt]: CONFLICT in a.txt"])
        for url in (
            "widgets",
            "https://github.com//widgets",
            "https://github.com/ac me/widgets",
            # Exactly owner/repo after the host: the last two of more parts are no longer read.
            "https://github.com/extra/acme/widgets",
        ):
            with self.subTest(url=url):
                self.set_origin(url)
                got = self.run_check([prs[0]], "en")
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertIn(
                    f"cannot read an owner and a repository from origin's URL {url}", got.stderr
                )

    def test_a_credential_in_origins_url_reaches_neither_gh_nor_a_message(self) -> None:
        """gh gets origin's host, owner and repository, never the URL, so a token in it is not in
        gh's argv and the process list; a refusal prints the URL without it (tsk-wtypyywf2vv1)."""
        prs = self.scenario()
        self.set_origin("https://user:tok3n@github.com/acme/widgets.git")
        got = self.run_check([prs[0]], "en")
        self.assertEqual(got.returncode, 1, got.stderr)
        self.assertEqual(got.stdout.splitlines(), ["#7 [a.txt]: CONFLICT in a.txt"])
        argv = (self.bin / "argv.txt").read_text()
        self.assertIn("repos/acme/widgets/pulls", argv)
        self.assertNotIn("tok3n", argv)
        self.set_origin("https://user:tok3n@github.com/extra/acme/widgets")
        got = self.run_check([prs[0]], "en")
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn("origin's URL https://github.com/extra/acme/widgets", got.stderr)
        self.assertNotIn("tok3n", got.stdout + got.stderr)

    def test_the_list_comes_from_origins_host(self) -> None:
        """gh is asked origin's host, whatever GH_HOST says: another server with an empty list of
        a repository of the same name would read as "no open pull request" (exit 0). A loopback
        proxy stands for github.com; a URL without a host (a local path) stops the check. The
        whole table of URLs is tools/test_origin.py's."""
        prs = self.scenario()
        cases = {
            "https://github.com/acme/widgets.git": "github.com",
            "http://local_proxy@127.0.0.1:9/git/acme/widgets": "github.com",
            "ssh://git@ghe.example.com:2222/acme/widgets.git": "ghe.example.com",
            "git@ghe.example.com:acme/widgets.git": "ghe.example.com",
            "https://127.example.com/acme/widgets.git": "127.example.com",
            "http://127.0.0.1:9/git/acme/widgets": "github.com",
            "http://LocalHost:9/git/acme/widgets": "github.com",
        }
        for url, host in cases.items():
            with self.subTest(url=url):
                self.set_origin(url)
                (self.bin / "host.txt").write_text(host)
                got = self.run_check([prs[0]], "en", extra={"GH_HOST": "other.example"})
                self.assertEqual(got.returncode, 1, got.stderr)
                self.assertEqual(got.stdout.splitlines(), ["#7 [a.txt]: CONFLICT in a.txt"])
        for url in (
            "/srv/git/acme/widgets.git",
            "file://localhost/srv/git/acme/widgets.git",
            # The scheme in any case: a loopback host here is no proxy (tsk-dest4a10zfw9).
            "FILE://localhost/srv/git/acme/widgets.git",
            "File://127.0.0.1/srv/git/acme/widgets.git",
        ):
            with self.subTest(url=url):
                self.set_origin(url)
                got = self.run_check([prs[0]], "en")
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertIn(f"origin's URL {url}", got.stderr)
                self.assertEqual(got.stdout, "")

    def test_an_empty_list_from_origins_host_exits_0(self) -> None:
        """No open pull request on the right server: nothing to check, exit 0."""
        self.scenario()
        got = self.run_check([], "en")
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(
            got.stdout.strip(), "overlap: no open pull request changes a file of mine"
        )

    def test_a_file_the_pull_request_renames_is_shared(self) -> None:
        """mine edits b.txt, #16 renames it: the pull request is checked, not skipped."""
        self.git("checkout", "-q", "--detach", self.base)
        self.git("mv", "b.txt", "renamed.txt")
        self.git("commit", "-q", "-m", "pr 16")
        head = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "origin", f"{head}:refs/pull/16/head")
        self.git("checkout", "-q", "-b", "mine", self.base)
        self.commit({"b.txt": lines("b1", "mine")}, "mine")
        got = self.run_check([{"number": 16, "head": head, "name": "pr-16"}], "en")
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(got.stdout.splitlines(), ["#16 [b.txt]: clean"])

    def test_a_path_beyond_ascii_is_shared_and_named_as_it_is(self) -> None:
        pr = self.pull_request(17, self.base, {"grüße.txt": lines("seventeen")})
        self.git("checkout", "-q", "-b", "mine", self.base)
        self.commit({"grüße.txt": lines("mine")}, "mine")
        got = self.run_check([pr], "en")
        self.assertEqual(got.returncode, 1, got.stderr)
        self.assertEqual(got.stdout.splitlines(), ["#17 [grüße.txt]: CONFLICT in grüße.txt"])

    def test_paths_are_compared_bytewise_whatever_the_locale(self) -> None:
        """Paths whose order differs between a German collation and bytes (case, `-`, `_`)
        come out in byte order and without a word from `sort` or `comm`, in every locale."""
        names = ["web_b.txt", "Zeta.txt", "web-a.txt", "Web.txt"]
        theirs = {name: lines(name) for name in [*names, "b-only.txt", "Y_only.txt"]}
        pr = self.pull_request(14, self.base, theirs)
        self.git("checkout", "-q", "-b", "mine", self.base)
        own = {name: lines(f"{name} mine") for name in [*names, "A-only.txt", "x_only.txt"]}
        self.commit(own, "mine")
        for locale in LOCALES:
            with self.subTest(locale=locale):
                got = self.run_check([pr], locale)
                self.assertEqual(got.stderr, "")
                self.assertEqual(
                    got.stdout.splitlines(),
                    [
                        "#14 [Web.txt,Zeta.txt,web-a.txt,web_b.txt]: CONFLICT in"
                        " Web.txt,Zeta.txt,web-a.txt,web_b.txt"
                    ],
                )

    # Where gh does not run (a runner's placed session), the list comes from a file the agent
    # saved from `maity gh pr list` (tsk-9gky71wychvj), whose text output is one line a pull
    # request: `<number> <head> <true|false> <branch>`, `true` for a head on a fork.

    def list_file(self, prs: list[dict[str, object]], name: str = "prs.txt") -> str:
        """The list as `maity gh pr list` prints it, saved where the agent would save it."""
        path = self.tmp / name
        path.write_text(
            "".join(
                f"{pr['number']} {pr['head']} {str('head_repo' in pr).lower()} {pr['name']}\n"
                for pr in prs
            ),
            encoding="utf-8",
        )
        return str(path)

    def path_without_gh(self) -> str:
        """A PATH with every program of the caller's but gh (which sits beside git in
        /usr/bin on many machines, so dropping a directory would drop git too)."""
        bare = self.tmp / "no-gh"
        if bare.is_dir():
            return str(bare)
        bare.mkdir()
        for folder in os.environ["PATH"].split(os.pathsep):
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for name in names:
                link = bare / name
                target = os.path.join(folder, name)
                if name == "gh" or os.path.lexists(link):
                    continue
                if os.path.isfile(target) and os.access(target, os.X_OK):
                    link.symlink_to(target)
        self.assertIsNone(shutil.which("gh", path=str(bare)))
        return str(bare)

    def test_a_saved_list_gives_gh_s_lines_and_exit_without_gh(self) -> None:
        """The same scenario through gh and through --prs-file without gh on the PATH: the same
        lines and exit code, in German and English, and gh is not run."""
        prs = self.scenario()
        for locale in LOCALES:
            for listed in (prs, [pr for pr in prs if pr["number"] != 7]):
                with self.subTest(locale=locale, count=len(listed)):
                    listing = self.list_file(listed)
                    by_gh = self.run_check(listed, locale)
                    (self.bin / "argv.txt").unlink()
                    by_file = self.run_check(
                        listed,
                        locale,
                        extra={"PATH": self.path_without_gh()},
                        args=("--prs-file", listing),
                    )
                    self.assertEqual(by_file.stderr, "")
                    self.assertEqual(
                        (by_file.returncode, by_file.stdout), (by_gh.returncode, by_gh.stdout)
                    )
                    self.assertFalse((self.bin / "argv.txt").exists())
        self.assertEqual(self.git("for-each-ref", "refs/maity-overlap"), "")

    def test_a_saved_list_is_used_where_gh_is_on_the_path_too(self) -> None:
        """--prs-file wins over gh: gh is not asked, and `--prs-file=<file>` reads the same."""
        prs = self.scenario()
        listing = self.list_file([prs[0]])
        for args in (("--prs-file", listing), (f"--prs-file={listing}",)):
            with self.subTest(args=args):
                got = self.run_check(prs, "en", args=args)
                self.assertEqual(got.returncode, 1, got.stderr)
                self.assertEqual(got.stdout.splitlines(), ["#7 [a.txt]: CONFLICT in a.txt"])
                self.assertFalse((self.bin / "argv.txt").exists())

    def test_a_saved_list_leaves_out_the_branchs_own_pull_request_but_not_a_forks(self) -> None:
        """By branch name from this repository; a fork's branch of the same name is checked."""
        prs = self.scenario()
        own = {**prs[0], "name": "mine"}
        got = self.run_check([], "en", args=("--prs-file", self.list_file([own])))
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(got.stdout.strip(), "overlap: no open pull request changes a file of mine")
        fork = {**own, "head_repo": "someone/widgets"}
        got = self.run_check([], "en", args=("--prs-file", self.list_file([fork])))
        self.assertEqual(got.returncode, 1, got.stderr)
        self.assertEqual(got.stdout.splitlines(), ["#7 [a.txt]: CONFLICT in a.txt"])

    def test_without_gh_or_a_saved_list_the_check_names_the_way_through_maity_gh(self) -> None:
        """gh missing, or there but refused (a sandbox's denial, no login): exit 2 with the
        command to save the list from, never a "no open pull request"."""
        prs = self.scenario()
        got = self.run_check(prs, "en", extra={"PATH": self.path_without_gh()})
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn("needs the gh CLI", got.stderr)
        self.assertIn("`maity gh pr list`", got.stderr)
        self.assertIn("--prs-file <file>", got.stderr)
        self.assertEqual(got.stdout, "")
        (self.bin / "gh").write_text("#!/usr/bin/env bash\necho 'gh: denied' >&2\nexit 1\n")
        got = self.run_check(prs, "en")
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn("listing the open pull requests of acme/widgets on github.com failed", got.stderr)
        self.assertIn("`maity gh pr list`", got.stderr)
        self.assertEqual(got.stdout, "")

    def test_a_saved_list_that_is_empty_or_unreadable_stops_the_check(self) -> None:
        """`maity gh pr list` prints nothing when it fails, so an empty file is not "none open"
        (that would be exit 0): exit 2, as for a file that is missing or no file."""
        self.scenario()
        empty = self.tmp / "empty.txt"
        empty.write_text("")
        blank = self.tmp / "blank.txt"
        blank.write_text("\n \n")
        cases = {
            "empty": (("--prs-file", str(empty)), "lists no pull request"),
            "blanks": (("--prs-file", str(blank)), "lists no pull request"),
            "missing": (("--prs-file", str(self.tmp / "none.txt")), "cannot read the list"),
            "a directory": (("--prs-file", str(self.tmp)), "cannot read the list"),
            "no file named": (("--prs-file",), "--prs-file needs a file"),
            "an empty name": (("--prs-file=",), "--prs-file needs a file"),
        }
        for case, (args, message) in cases.items():
            with self.subTest(case=case):
                got = self.run_check(
                    [],
                    "en",
                    branch="" if case == "no file named" else "mine",
                    extra={"PATH": self.path_without_gh()},
                    args=args,
                )
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertIn(message, got.stderr)
                if message == "lists no pull request":
                    # The case this costs is named: a repository with none open.
                    self.assertIn("if none is open, there is nothing to check against", got.stderr)
                self.assertEqual(got.stdout, "")

    def test_a_saved_list_of_another_shape_stops_the_check(self) -> None:
        """Checked line by line as gh's answer is: `--json` output, a carriage return, a short
        head, a pull request twice: exit 2, never fewer pull requests."""
        prs = self.scenario()
        seven = prs[0]
        line = f"7 {seven['head']} false pr-7"
        cases = {
            "json": json.dumps(
                [{"number": 7, "headRefOid": seven["head"], "headRefName": "pr-7",
                  "isCrossRepository": False}]
            ),
            "crlf": f"{line}\r\n",
            "control byte in the branch": f"7 {seven['head']} false pr\x01-7\n",
            "short head": f"7 {str(seven['head'])[:39]} false pr-7\n",
            "twice": f"{line}\n{line}\n",
        }
        for case, text in cases.items():
            with self.subTest(case=case):
                listing = self.tmp / "odd.txt"
                listing.write_text(text, newline="")
                got = self.run_check([], "en", args=("--prs-file", str(listing)))
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertEqual(got.stdout, "")
                self.assertRegex(got.stderr, "unexpected line|is listed twice")

    def test_a_branch_name_beyond_ascii_reads_the_same_in_the_c_locale(self) -> None:
        """tsk-enwdjj893ebj: Git for Windows' bash in the C locale refused the row of
        `日本/ブランチ` by `[^[:space:][:cntrl:]]` (exit 2) and took `feat/café`. The name is now
        tested only for the ASCII bytes it may not hold. In the C locale and in UTF-8, through gh
        and through a saved list, a name beyond ASCII (`feat/Åà` holds the UTF-8 bytes 0x85 and
        0xa0, which a class may count as a control and a space) is checked like any other, and
        the branch's own row is still left out by such a name."""
        prs = self.scenario()
        seven = prs[0]
        locales = (("C", C_LOCALE), ("C.UTF-8", {}))
        for label, locale in locales:
            for name in ("feat/café", "日本/ブランチ", "feat/Åà"):
                row = {**seven, "name": name}
                for path, args in (("gh", ()), ("file", ("--prs-file", self.list_file([row])))):
                    with self.subTest(locale=label, name=name, path=path):
                        got = self.run_check([row], "en", extra=locale, args=args)
                        self.assertEqual(got.returncode, 1, got.stderr)
                        self.assertEqual(got.stdout.splitlines(), ["#7 [a.txt]: CONFLICT in a.txt"])
        own = "日本/ブランチ"
        self.git("branch", own, "mine")
        row = {**seven, "name": own}
        for label, locale in locales:
            for path, args in (("gh", ()), ("file", ("--prs-file", self.list_file([row])))):
                with self.subTest(locale=label, own=own, path=path):
                    got = self.run_check([row], "en", branch=own, extra=locale, args=args)
                    self.assertEqual(got.returncode, 0, got.stderr)
                    self.assertEqual(
                        got.stdout.strip(), f"overlap: no open pull request changes a file of {own}"
                    )

    def test_a_space_or_control_byte_in_a_row_stops_the_check_in_every_locale(self) -> None:
        """A space or an ASCII control byte in the branch name, and a row whose fields are not
        joined by exactly one space each, stop the check with exit 2 in the C locale, in C.UTF-8
        and in a UTF-8 locale whose collation widens a bracket range (de_DE.UTF-8 and the like,
        where installed); the cases of the name through gh as well."""
        prs = self.scenario()
        seven = prs[0]
        head = seven["head"]
        names = {
            "tab": "pr\t7",
            "carriage return": "pr\r7",
            "carriage return at the end": "pr-7\r",
            "escape": "pr\x1b[2J",
            "DEL": "pr\x7f7",
            "start of heading": "\x01pr-7",
            "unit separator": "pr-7\x1f",
            "vertical tab": "pr\x0b7",
            "form feed": "pr\x0c7",
            "an extra field": "pr-7 extra",
            "no branch": "",
        }
        rows = {
            **{case: f"7 {head} false {name}" for case, name in names.items()},
            "no branch field": f"7 {head} false",
            "a doubled space": f"7  {head} false pr-7",
            "a leading space": f" 7 {head} false pr-7",
            "a trailing space": f"7 {head} false pr-7 ",
            "a fork flag beyond ASCII": f"7 {head} falsé pr-7",
        }
        listing = self.tmp / "odd.txt"
        locales, widening = row_locales()
        for label, locale in locales:
            for case, row in rows.items():
                with self.subTest(locale=label, case=case, path="file"):
                    listing.write_bytes(f"{row}\n".encode())
                    got = self.run_check([], "en", extra=locale, args=("--prs-file", str(listing)))
                    self.assertEqual(got.returncode, 2, got.stdout)
                    self.assertEqual(got.stdout, "")
                    self.assertIn("unexpected line in the list of open pull requests", got.stderr)
            for case, name in names.items():
                with self.subTest(locale=label, case=case, path="gh"):
                    got = self.run_check([{**seven, "name": name}], "en", extra=locale)
                    self.assertEqual(got.returncode, 2, got.stdout)
                    self.assertEqual(got.stdout, "")
                    self.assertIn("unexpected line in the list of open pull requests", got.stderr)
        self.skip_without_a_widening_locale(widening)

    def skip_without_a_widening_locale(self, widening: list[str]) -> None:
        """Called last: the test ran in C and C.UTF-8, and says that no third locale was there."""
        if not widening:
            self.skipTest(
                f"none of {', '.join(RANGE_LOCALES)} and no other UTF-8 locale that `locale -a` "
                "lists is installed with ranges beyond ASCII; C and C.UTF-8 were checked"
            )

    def test_a_backslash_in_a_branch_name_is_read_as_it_is(self) -> None:
        """Every `read` of a row is `read -r`: without it bash takes a backslash as an escape and
        one before the line's end as a continuation. A row of this repository named `mi\\ne` is
        not the branch `mine`'s own and is checked (read as `mine` it would be left out, exit 0),
        and a row whose name ends in a backslash does not swallow the row after it. No git branch
        name holds a backslash, so such a row is another's to explain, but it is one row with one
        name, as listed. Through gh and through a saved list, in every locale of the row check."""
        prs = self.scenario()
        seven, nine = prs[0], prs[2]
        conflict = "#7 [a.txt]: CONFLICT in a.txt"
        cases = {
            "inside, an escape away from the branch's own name": (
                [{**seven, "name": "mi\\ne"}],
                [conflict],
            ),
            "at the end, before another row": (
                [{**seven, "name": "pr-7\\"}, nine],
                [conflict, "#9 [a.txt]: clean"],
            ),
        }
        locales, widening = row_locales()
        for label, locale in locales:
            for case, (listed, expected) in cases.items():
                for path, args in (("gh", ()), ("file", ("--prs-file", self.list_file(listed)))):
                    with self.subTest(locale=label, case=case, path=path):
                        got = self.run_check(listed, "en", extra=locale, args=args)
                        self.assertEqual(got.returncode, 1, got.stderr)
                        self.assertEqual(got.stdout.splitlines(), expected)
        self.skip_without_a_widening_locale(widening)

    def test_a_forks_branch_of_the_same_name_beyond_ascii_is_checked(self) -> None:
        """The branch's own row is left out by a name beyond ASCII (the test of the C locale
        above); a fork's row, or a deleted fork's, that shares that name is another's and is
        checked, in every locale of the row check, through gh and through a saved list."""
        prs = self.scenario()
        own = "日本/ブランチ"
        self.git("branch", own, "mine")
        locales, widening = row_locales()
        for label, locale in locales:
            for head_repo in ("someone/widgets", None):
                row = {**prs[0], "name": own, "head_repo": head_repo}
                for path, args in (("gh", ()), ("file", ("--prs-file", self.list_file([row])))):
                    with self.subTest(locale=label, head_repo=head_repo, path=path):
                        got = self.run_check([row], "en", branch=own, extra=locale, args=args)
                        self.assertEqual(got.returncode, 1, got.stderr)
                        self.assertEqual(got.stdout.splitlines(), ["#7 [a.txt]: CONFLICT in a.txt"])
        self.skip_without_a_widening_locale(widening)

    def test_a_number_or_commit_beyond_ascii_stops_the_check_in_every_locale(self) -> None:
        """tsk-enwdjj893ebj, review A3202: bash in a German or US English UTF-8 locale took an
        Arabic-Indic digit for `[0-9]` and accented letters for `[0-9a-f]`. The number and the
        commit are now matched by lists of ASCII characters, so a saved line with `١` as its
        number or forty `é` as its commit stops the check with exit 2 in C, in C.UTF-8 and in a
        locale whose ranges take them."""
        head = self.scenario()[0]["head"]
        rows = {
            "an Arabic-Indic digit as the number": f"١ {head} false pr-7",
            "an Arabic-Indic digit after an ASCII one": f"7١ {head} false pr-7",
            "forty accented letters as the commit": f"7 {'é' * 40} false pr-7",
            "sixty-four accented letters as the commit": f"7 {'é' * 64} false pr-7",
        }
        locales = [("C", C_LOCALE), ("C.UTF-8", {})]
        widening = range_widening_locales()
        locales += [(name, {"LANG": name, "LC_ALL": name}) for name in widening]
        listing = self.tmp / "beyond-ascii.txt"
        for label, locale in locales:
            for case, row in rows.items():
                with self.subTest(locale=label, case=case):
                    listing.write_bytes(f"{row}\n".encode())
                    got = self.run_check([], "en", extra=locale, args=("--prs-file", str(listing)))
                    self.assertEqual(got.returncode, 2, got.stdout)
                    self.assertEqual(got.stdout, "")
                    self.assertIn("unexpected line in the list of open pull requests", got.stderr)
        self.skip_without_a_widening_locale(widening)

    def test_a_saved_list_of_another_repository_stops_the_check(self) -> None:
        """A head origin serves other than the file names (another clone's list, a push since):
        exit 2, the message naming the file."""
        prs = self.scenario()
        seven = prs[0]
        self.git("checkout", "-q", "--detach", self.base)
        other = self.commit({"b.txt": lines("other")}, "another change numbered 7")
        self.git("push", "-q", "origin", f"+{other}:refs/pull/7/head")
        self.git("checkout", "-q", "mine")
        listing = self.list_file([seven])
        got = self.run_check([], "en", args=("--prs-file", listing))
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn(
            f"pull request 7 is at {seven['head']} in the list in {listing} but at {other}",
            got.stderr,
        )
        self.assertEqual(got.stdout, "")

    def test_a_stale_row_with_the_branchs_own_head_is_verified_before_it_is_left_out(self) -> None:
        """Review A3176: #7 shared mine's commit when it was listed and has moved on to a head
        that conflicts. The row's head is mine's, but it is fetched and compared before it is left
        out as mine: exit 2 with the head-mismatch message (the rule for any listed head origin
        no longer serves), never 0. Through gh and through a saved list alike."""
        self.scenario()
        mine = self.git("rev-parse", "mine")
        # Moved on by a force push, to a head that conflicts with mine in a.txt.
        self.git("checkout", "-q", "--detach", self.base)
        moved = self.commit(self.edit("a.txt", 1, "seven, moved on"), "pr 7 moves on")
        self.git("push", "-q", "origin", f"+{moved}:refs/pull/7/head")
        self.git("checkout", "-q", "mine")
        stale = {"number": 7, "head": mine, "name": "pr-7"}
        live = self.run_check([{**stale, "head": moved}], "en")
        self.assertEqual(live.returncode, 1, live.stderr)
        for path, args in (("gh", ()), ("file", ("--prs-file", self.list_file([stale])))):
            with self.subTest(path=path):
                got = self.run_check([stale], "en", args=args)
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertIn(f"pull request 7 is at {mine} in ", got.stderr)
                self.assertIn(f" but at {moved} on origin", got.stderr)
                self.assertEqual(got.stdout, "")

    def test_a_saved_list_with_a_nul_byte_stops_the_check(self) -> None:
        """Review A3176: `$(<file)` drops a NUL, so `fal\\0se` read as `false` and a clean pull
        request ended in 0 with only a warning. The byte itself is refused: exit 2."""
        prs = self.scenario()
        nine = prs[2]
        listing = self.tmp / "nul.txt"
        listing.write_bytes(f"9 {nine['head']} fal\0se pr-9\n".encode())
        got = self.run_check([], "en", args=("--prs-file", str(listing)))
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn("holds a NUL byte", got.stderr)
        self.assertNotIn("ignored null byte", got.stderr)
        self.assertEqual(got.stdout, "")

    def test_an_unknown_option_or_a_second_branch_stops_the_check(self) -> None:
        self.scenario()
        for args in (("--prs", "x"), ("mine", "other")):
            with self.subTest(args=args):
                got = self.run_check([], "en", branch="", args=args)
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertIn("usage: tools/overlap.sh [--prs-file <file>] [<branch>]", got.stderr)

    def stub_copy(self, body: str) -> None:
        """A `python3` first on the PATH for the script (by name, as it calls it to copy the
        saved list with tools/lib/read_once.py), running `body` with $REAL the real python3 and
        $SRC the file asked for; nothing else the script runs on the --prs-file path uses
        python3. `"$REAL" "$@"` runs the real copy."""
        real = shutil.which("python3")
        stub = self.bin / "python3"
        stub.write_text(f'#!/usr/bin/env bash\nREAL={real}\nSRC="${{@: -1}}"\n{body}\n')
        stub.chmod(0o755)

    def run_with_private_tmp(self, args: tuple[str, ...]):
        """The check with a TMPDIR of its own, so a snapshot left behind would show."""
        private = self.tmp / "private-tmp"
        private.mkdir(exist_ok=True)
        got = self.run_check([], "en", extra={"TMPDIR": str(private)}, args=args)
        self.assertEqual(list(private.iterdir()), [], "the snapshot is removed on exit")
        return got

    def test_a_read_error_after_a_valid_first_part_stops_the_check(self) -> None:
        """Closing review of #2389 at f83555ee: a read error must not let a valid first row pass
        (#9 clean, exit 0) while #7, unread, conflicts. The copy reports it by its exit status
        (read_once.py's 5, after copying the first row): exit 2, nothing on stdout."""
        prs = self.scenario()
        seven, nine = prs[0], prs[2]
        listing = self.list_file([nine, seven])
        first_row = Path(listing).read_text().splitlines()[0]
        self.stub_copy(f"printf '%s\\n' '{first_row}'\necho 'read error' >&2\nexit 5")
        got = self.run_with_private_tmp(("--prs-file", listing))
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn(f"reading the list of open pull requests {listing} failed", got.stderr)
        self.assertEqual(got.stdout, "")

    def test_the_check_parses_its_snapshot_never_the_file_again(self) -> None:
        """The list is copied once and only the copy is read: a copy of #9 (clean), the real one,
        after which the file is replaced with #7 (a conflict), still gives #9's answer, exit 0."""
        prs = self.scenario()
        seven, nine = prs[0], prs[2]
        listing = self.list_file([nine])
        replaced = f"7 {seven['head']} false pr-7\n"
        self.stub_copy(f'"$REAL" "$@" || exit\nprintf \'%s\' \'{replaced}\' >"$SRC"')
        got = self.run_with_private_tmp(("--prs-file", listing))
        self.assertEqual(Path(listing).read_text(), replaced, "the stub replaced the file")
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(got.stdout.splitlines(), ["#9 [a.txt]: clean"])

    @staticmethod
    def mem_fails() -> bool:
        """Whether /proc/self/mem is a regular file whose first byte cannot be read (EIO)."""
        mem = "/proc/self/mem"
        if not os.path.isfile(mem):
            return False
        try:
            with open(mem, "rb") as stream:
                stream.read(1)
        except OSError:
            return True
        return False

    def test_a_file_that_fails_to_read_stops_the_check_whatever_the_environment(self) -> None:
        """Google's second closing review of #2389: `--prs-file /proc/self/mem` is a regular file
        that fails at its first byte. With `prs` unset, and with `prs` exported as a clean #9
        while #7 conflicts on origin: exit 2 and nothing on stdout, never a crash's exit 1 or the
        inherited list's exit 0."""
        if not self.mem_fails():
            self.skipTest("/proc/self/mem is not a regular file that fails to read here")
        prs = self.scenario()
        nine = prs[2]
        for case, extra in {
            "prs unset": {},
            "prs exported": {"prs": f"9 {nine['head']} false pr-9"},
        }.items():
            with self.subTest(case=case):
                got = self.run_check([], "en", extra=extra, args=("--prs-file", "/proc/self/mem"))
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertEqual(got.stdout, "")

    def test_a_read_error_on_the_snapshot_stops_the_check(self) -> None:
        """bash's `read` returns 1 on a read error as at the end, but leaves its variable
        unassigned: the snapshot's read is checked for that. A `mktemp` that names
        /proc/self/mem and a copy that copies nothing make the snapshot read fail: exit 2,
        with `prs` unset (no unbound-variable crash, exit 1) and exported (no exit 0)."""
        if not self.mem_fails():
            self.skipTest("/proc/self/mem is not a regular file that fails to read here")
        prs = self.scenario()
        nine = prs[2]
        listing = self.list_file([nine])
        mktemp = self.bin / "mktemp"
        mktemp.write_text("#!/usr/bin/env bash\necho /proc/self/mem\n")
        mktemp.chmod(0o755)
        self.stub_copy("exit 0")
        for case, extra in {
            "prs unset": {},
            "prs exported": {"prs": f"9 {nine['head']} false pr-9"},
        }.items():
            with self.subTest(case=case):
                got = self.run_check([], "en", extra=extra, args=("--prs-file", listing))
                if "reading the list of open pull requests" in got.stderr:
                    self.skipTest("/proc/self/mem cannot be opened for writing here")
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertIn(f"reading the private copy of {listing} failed", got.stderr)
                self.assertEqual(got.stdout, "")

    def test_no_working_variable_comes_from_the_environment(self) -> None:
        """The caller's environment holds every working name with a harmful value: a list, a
        snapshot path to a file of the caller's, `refs/heads` as the run's refs, counters and
        arrays, and a NOT_IN_NAME of its own. The run is the clean one, and the caller's file and
        branches are left alone. The bytes a branch name may not hold are the script's, never the
        caller's: a NOT_IN_NAME of `p` refuses no `pr-7`, and one of `x` lets no tab through."""
        prs = self.scenario()
        seven, nine = prs[0], prs[2]
        listing = self.list_file([seven, nine])
        clean = self.run_check([], "en", args=("--prs-file", listing))
        sentinel = self.tmp / "keep.txt"
        sentinel.write_text("mine")
        hostile = {
            "prs": f"9 {nine['head']} false pr-9",
            "snap": str(sentinel),
            "tmp": "refs/heads",
            "listed": "x",
            "own_row": "7",
            "numbers": "9",
            "all": "9",
            "specs": "x",
            "found": "1",
            "conflicts": "0",
            "pr_count": "1",
            "listed_by": "x",
            "first": "x",
            "NOT_IN_NAME": "p",
        }
        got = self.run_check([], "en", extra=hostile, args=("--prs-file", listing))
        self.assertEqual((got.returncode, got.stdout), (clean.returncode, clean.stdout))
        self.assertEqual(clean.returncode, 1, clean.stderr)
        self.assertTrue(sentinel.exists())
        self.assertIn("refs/heads/main", self.git("for-each-ref", "--format=%(refname)"))
        tabbed = self.tmp / "tabbed.txt"
        tabbed.write_bytes(f"7 {seven['head']} false pr\t7\n".encode())
        got = self.run_check(
            [], "en", extra={**hostile, "NOT_IN_NAME": "x"}, args=("--prs-file", str(tabbed))
        )
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertEqual(got.stdout, "")
        self.assertIn("unexpected line in the list of open pull requests", got.stderr)

    def run_unblocked(self, fifo: Path, args: tuple[str, ...]):
        """The check with a bound on its time: a run still going after 30 s is blocked on the
        pipe, which no writer is ever attached to. The bound is the guard; it fails the test,
        after opening the pipe for writing once so that a reader left behind sees its end."""
        try:
            return self.run_check([], "en", args=args, timeout=30)
        except subprocess.TimeoutExpired:
            try:
                os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
            except OSError:
                pass
            self.fail(f"the check blocked on the pipe {fifo}")

    def test_a_pipe_as_the_saved_list_stops_the_check_unread(self) -> None:
        """A FIFO (or a device) could block the read forever or answer each open differently:
        only a regular file is read. The one open does not block and reads nothing: exit 2 at
        once, though no writer is ever attached."""
        self.scenario()
        fifo = self.tmp / "list.fifo"
        os.mkfifo(fifo)
        got = self.run_unblocked(fifo, ("--prs-file", str(fifo)))
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn(
            f"cannot read the list of open pull requests {fifo}: not a regular file", got.stderr
        )
        self.assertEqual(got.stdout, "")

    def test_a_list_swapped_for_a_pipe_before_the_copy_stops_the_check_at_once(self) -> None:
        """tsk-0z240rf1ay77: a regular file when the run starts, replaced by a pipe right before
        the copy opens it (the stand-in `python3` swaps it, then runs the real copy). The check
        once tested the path and opened it again, and that second open blocked; now the copy
        opens it once without blocking and checks what it opened: exit 2 within the bound."""
        prs = self.scenario()
        listing = Path(self.list_file([prs[2]]))
        self.assertTrue(listing.is_file())
        self.stub_copy('rm -f -- "$SRC" && mkfifo -- "$SRC" || exit 9\nexec "$REAL" "$@"')
        got = self.run_unblocked(listing, ("--prs-file", str(listing)))
        self.assertTrue(listing.is_fifo(), "the stand-in swapped the file for a pipe")
        self.assertEqual(got.returncode, 2, got.stdout)
        self.assertIn(
            f"cannot read the list of open pull requests {listing}: not a regular file",
            got.stderr,
        )
        self.assertEqual(got.stdout, "")

    def test_a_saved_list_reads_the_same_with_or_without_its_last_newline(self) -> None:
        """The whole file in one read keeps its newlines: a last line without one, or blank lines
        after it, give the same lines and exit as the list as printed."""
        prs = self.scenario()
        printed = Path(self.list_file(prs)).read_text()
        expected = self.run_check(prs, "en")
        for case, text in {
            "no final newline": printed.rstrip("\n"),
            "blank lines after": printed + "\n\n",
            "a blank line between": printed.replace("\n", "\n\n", 1),
        }.items():
            with self.subTest(case=case):
                listing = self.tmp / "variant.txt"
                listing.write_text(text)
                got = self.run_check([], "en", args=("--prs-file", str(listing)))
                self.assertEqual(
                    (got.returncode, got.stdout, got.stderr),
                    (expected.returncode, expected.stdout, ""),
                )

    def test_a_long_saved_list_is_read_whole(self) -> None:
        """251 rows, #7 the last: the one read takes every row, as gh's paged list does."""
        prs = self.scenario()
        listed = self.many([prs[0]])
        got = self.run_check([], "en", args=("--prs-file", self.list_file(listed)))
        self.assertEqual(got.returncode, 1, got.stderr)
        self.assertEqual(got.stdout.splitlines(), ["#7 [a.txt]: CONFLICT in a.txt"])

    def test_a_second_prs_file_stops_the_check(self) -> None:
        """Review A3177: a repeated --prs-file took the last one. Now, in either form and in any
        order, it stops with exit 2 and the usage, like a second branch; both files are good
        lists, so only the repetition is refused."""
        prs = self.scenario()
        first = self.list_file([prs[0]], "first.txt")
        second = self.list_file([prs[2]], "second.txt")
        for args in (
            ("--prs-file", first, "--prs-file", second),
            (f"--prs-file={first}", f"--prs-file={second}"),
            ("--prs-file", first, f"--prs-file={second}"),
            (f"--prs-file={first}", "--prs-file", second),
            ("--prs-file", first, "--prs-file", first),
        ):
            with self.subTest(args=args):
                got = self.run_check([], "en", args=args)
                self.assertEqual(got.returncode, 2, got.stdout)
                self.assertIn("more than one --prs-file given", got.stderr)
                self.assertIn("usage: tools/overlap.sh [--prs-file <file>] [<branch>]", got.stderr)
                self.assertEqual(got.stdout, "")


READ_ONCE = Path(__file__).parent / "lib" / "read_once.py"


class ReadOnceTest(unittest.TestCase):
    """tools/lib/read_once.py, the copy overlap.sh makes of a saved list: one open that never
    blocks, the opened file checked, its bytes copied as they are."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def copy(self, *args: str, pipe: Path | None = None) -> subprocess.CompletedProcess[bytes]:
        try:
            return subprocess.run(
                ["python3", "-I", str(READ_ONCE), *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            if pipe is not None:
                try:
                    os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
                except OSError:
                    pass
            self.fail("the copy blocked")

    def test_a_regular_file_is_copied_byte_for_byte(self) -> None:
        data = b"7 abc false pr-7\r\n\x00\xff no final newline"
        source = self.tmp / "list.txt"
        source.write_bytes(data)
        got = self.copy(str(source))
        self.assertEqual((got.returncode, got.stdout, got.stderr), (0, data, b""))

    def test_an_empty_file_is_copied_empty(self) -> None:
        source = self.tmp / "empty.txt"
        source.write_bytes(b"")
        got = self.copy(str(source))
        self.assertEqual((got.returncode, got.stdout), (0, b""))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_a_pipe_without_a_writer_is_refused_without_blocking(self) -> None:
        pipe = self.tmp / "list.fifo"
        os.mkfifo(pipe)
        got = self.copy(str(pipe), pipe=pipe)
        self.assertEqual((got.returncode, got.stdout), (4, b""))

    def test_what_is_not_a_regular_file_is_refused(self) -> None:
        cases = {"a directory": str(self.tmp)}
        if os.path.exists(os.devnull) and not os.path.isfile(os.devnull):
            cases["a device"] = os.devnull
        for case, path in cases.items():
            with self.subTest(case=case):
                got = self.copy(path)
                self.assertIn(got.returncode, (3, 4) if case == "a directory" else (4,))
                self.assertEqual(got.stdout, b"")

    def test_a_missing_file_is_not_opened(self) -> None:
        got = self.copy(str(self.tmp / "none.txt"))
        self.assertEqual((got.returncode, got.stdout), (3, b""))

    def test_a_file_that_fails_to_read_is_a_read_error(self) -> None:
        if not OverlapTest.mem_fails():
            self.skipTest("/proc/self/mem is not a regular file that fails to read here")
        got = self.copy("/proc/self/mem")
        self.assertEqual((got.returncode, got.stdout), (5, b""))

    def test_one_file_or_nothing(self) -> None:
        for args in ((), ("a", "b")):
            with self.subTest(args=args):
                self.assertEqual(self.copy(*args).returncode, 7)


class RangeWideningLocalesTest(unittest.TestCase):
    """Which locales the row tests take for their range-widening leg, with the probe and the
    listing stood in for, so the answer does not hang on what this machine has installed."""

    def choose(self, named: tuple[str, ...], listed: list[str], widening: set[str]) -> list[str]:
        self.probed: list[str] = []
        self.listings = 0

        def widens(name: str) -> bool:
            self.probed.append(name)
            return name in widening

        def installed_names() -> list[str]:
            self.listings += 1
            return listed

        return range_widening_locales(named, installed_names, widens)

    def test_the_named_ones_that_qualify_and_no_listing(self) -> None:
        got = self.choose(
            ("de_DE.UTF-8", "en_US.UTF-8", "de_AT.UTF-8"),
            ["de_CH.utf8"],
            {"de_DE.UTF-8", "de_AT.UTF-8", "de_CH.utf8"},
        )
        self.assertEqual(got, ["de_DE.UTF-8", "de_AT.UTF-8"])
        self.assertEqual(self.listings, 0)
        self.assertNotIn("de_CH.utf8", self.probed)

    def test_without_a_named_one_the_first_installed_one_that_qualifies(self) -> None:
        """The machine of the review: de_CH alone widens and is not among the names. The search
        stops at it, the named name the listing repeats is not probed twice."""
        got = self.choose(
            ("de_DE.UTF-8", "en_US.UTF-8"),
            ["C.utf8", "en_US.UTF-8", "de_CH.utf8", "fr_CH.utf8"],
            {"de_CH.utf8", "fr_CH.utf8"},
        )
        self.assertEqual(got, ["de_CH.utf8"])
        self.assertEqual(self.probed, ["de_DE.UTF-8", "en_US.UTF-8", "C.utf8", "de_CH.utf8"])

    def test_none_where_nothing_qualifies(self) -> None:
        self.assertEqual(self.choose(("de_DE.UTF-8",), ["C.utf8"], set()), [])
        self.assertEqual(self.choose(("de_DE.UTF-8",), [], set()), [])

    def test_the_listing_keeps_the_utf8_names_however_spelled(self) -> None:
        printed = b"C\nC.utf8\nPOSIX\nde_AT.utf8\nde_CH.UTF-8\nde_DE\nde_DE@euro\nfran\xe7ais\n"
        printed += b"sr_RS.utf8@latin\nde_DE.iso88591\n"
        done = subprocess.CompletedProcess(["locale", "-a"], 1, printed, b"")
        with mock.patch.object(subprocess, "run", return_value=done) as run:
            got = installed_utf8_locales()
        self.assertEqual(run.call_args.args[0], ["locale", "-a"])
        self.assertEqual(got, ["C.utf8", "de_AT.utf8", "de_CH.UTF-8", "sr_RS.utf8@latin"])

    def test_no_listing_without_the_locale_command(self) -> None:
        with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError("locale")):
            self.assertEqual(installed_utf8_locales(), [])


if __name__ == "__main__":
    unittest.main()
