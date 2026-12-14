"""tools/action_advisories.py, without the network: a stand-in answers every API call from fixtures.

    python3 -m unittest discover -s tools -p 'test_action_advisories.py'
"""

from __future__ import annotations

import contextlib
import io
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from collections import Counter
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import action_advisories as aa  # noqa: E402
from test_mariadb_workflow import Yaml, YamlError  # noqa: E402

A = "a" * 40
B = "b" * 40
T = "c" * 40  # an annotated tag object
API = aa.API


def refs_url(repo: str, tag: str) -> str:
    return "%s/repos/%s/git/matching-refs/tags/%s" % (API, repo, tag)


def tag_url(repo: str, sha: str) -> str:
    return "%s/repos/%s/git/tags/%s" % (API, repo, sha)


def ref(tag: str, sha: str, kind: str = "commit") -> dict[str, Any]:
    return {"ref": "refs/tags/%s" % tag, "object": {"type": kind, "sha": sha}}


def advisory(ghsa: str, rng: str, patched: str | None = "1.2.4", name: str = "o/r", **extra: Any) -> dict[str, Any]:
    return {
        "ghsa_id": ghsa, "severity": "high", "withdrawn_at": None,
        "vulnerabilities": [{"package": {"ecosystem": "actions", "name": name}, "vulnerable_version_range": rng, "first_patched_version": patched}],
        **extra,
    }


GHSA1 = "GHSA-2222-3333-4444"
GHSA2 = "GHSA-5555-6666-7777"


class FakeApi:
    """URL -> answer; a list answer may be paged as [(page, next_url), ...]. An exception answer is raised."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[str] = []

    def __call__(self, url: str) -> tuple[Any, str | None]:
        self.calls.append(url)
        if url not in self.answers:
            raise AssertionError("unexpected call %s" % url)
        answer = self.answers[url]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            return answer
        return answer, None


def clean_api(repo: str = "o/r", tag: str = "v1.2.3", sha: str = A, version: str = "1.2.3") -> dict[str, Any]:
    return {
        refs_url(repo, tag): [ref(tag, sha), ref(tag + "0", B)],
        aa.advisories_url(repo, version): [],
        aa.advisories_url(repo, None): [],
    }


def tree(workflows: dict[str, str], actions: dict[str, str] | None = None) -> Path:
    root = Path(tempfile.mkdtemp())
    (root / ".github/workflows").mkdir(parents=True)
    for name, text in workflows.items():
        (root / ".github/workflows" / name).write_text(text, encoding="utf-8")
    for name, text in (actions or {}).items():
        (root / ".github/actions" / name).mkdir(parents=True)
        (root / ".github/actions" / name / "action.yml").write_text(text, encoding="utf-8")
    return root


WORKFLOW = (
    "jobs:\n  a:\n    steps:\n"
    "      - uses: o/r@%s # v1.2.3\n"  # line 4
    "      - name: x\n        uses: o/r@%s # v1.2.3\n"  # line 6
    "      - uses: ./.github/actions/x\n"
    "      - uses: docker://alpine:3\n"
) % (A, A)


class Pins(unittest.TestCase):
    def test_both_forms_paths_quotes_and_skips(self) -> None:
        text = (
            "steps:\n"
            "  - uses: o/r@%s # v1.2.3\n"
            "    with:\n      x: 1\n"
            "  - name: n\n    uses: o/r/sub/dir@%s   #   v2.0.0 the comment goes on\n"
            "  - uses: 'o/q@%s' # lint-v0.20.3.1\n"
            "  - uses: ./.github/actions/x\n"
            "  - uses: docker://alpine@sha256:abc\n"
            "jobs:\n  call:\n    uses: o/w/.github/workflows/w.yml@%s # v3\n"
            "  local:\n    uses: ./.github/workflows/w.yml\n"
        ) % (A, A, B, A)
        pins, findings = aa.parse_pins("w.yml", text)
        self.assertEqual(findings, [])
        self.assertEqual(
            [(p.line, p.action, p.repo, p.ref, p.tag) for p in pins],
            [
                (2, "o/r", "o/r", A, "v1.2.3"),
                (6, "o/r/sub/dir", "o/r", A, "v2.0.0"),
                (7, "o/q", "o/q", B, "lint-v0.20.3.1"),
                (12, "o/w/.github/workflows/w.yml", "o/w", A, "v3"),
            ],
        )

    def test_a_missing_comment_and_a_ref_that_is_no_sha_are_findings(self) -> None:
        text = (
            "  - uses: o/r@%s\n"
            "  - uses: o/r@%s # pinned: see above\n"
            "  - uses: o/r@v4 # v4\n"
            "  - uses: o/r@%s # v1\n"
            "  - uses: something-odd # v1\n"
        ) % (A, A, A[:39])
        _, findings = aa.parse_pins("w.yml", text)
        self.assertEqual(
            [(f.pin.line, f.kind) for f in findings],
            [(1, "no version comment"), (2, "no version comment"), (3, "not pinned by commit SHA"), (4, "not pinned by commit SHA"),
             (5, "not an owner/repo@ref reference")],
        )

    def test_the_repository_pins_are_all_found_and_agree_with_the_strict_reader(self) -> None:
        pins, findings = aa.read_pins(aa.ROOT)
        self.assertEqual(findings, [])
        # 13 distinct outside actions when this was written, every one pinned by SHA with a tag
        self.assertGreaterEqual(len({p.action for p in pins}), 13)
        self.assertTrue(all(aa.SHA.match(p.ref) and p.tag for p in pins))
        # the linter action's `lint-v<schema>.<n>` tag reads as a version too
        ktw = {p.tag for p in pins if p.action == "oliver-zehentleitner/keep-the-why"}
        self.assertEqual(len(ktw), 1)
        self.assertIsNotNone(aa.version_of(ktw.pop() or ""))
        # Counter-check: every line that starts a `uses:` key, outside ./ and docker://, is a pin.
        loose = re.compile(r"""(?m)^[ -]*uses:[ \t]*["']?(?![ \t"']|\./|docker://)""")
        lines = sum(len(loose.findall(path.read_text(encoding="utf-8"))) for path in aa.files(aa.ROOT))
        self.assertEqual(len(pins), lines)
        self.assertGreaterEqual(len(pins), 60)
        # And every `uses` value the strict YAML reader finds is one, in each file it reads (it refuses
        # some forms other workflows use, such as `{}`; the two workflows with issue jobs must be read).
        read = set()
        for path in aa.files(aa.ROOT):
            name = path.relative_to(aa.ROOT).as_posix()
            try:
                values = uses_values(Yaml(path.read_text(encoding="utf-8")).parse())
            except YamlError:
                continue
            read.add(name)
            theirs = Counter(v for v in values if not v.startswith(("./", "docker://")))
            ours = Counter("%s@%s" % (p.action, p.ref) for p in pins if p.file == name)
            self.assertEqual(ours, theirs, name)
        self.assertLessEqual({".github/workflows/audit.yml", ".github/workflows/hub-mariadb.yml"}, read)


def uses_values(node: Any) -> list[str]:
    if isinstance(node, dict):
        out = [node["uses"]] if isinstance(node.get("uses"), str) else []
        return out + [v for value in node.values() for v in uses_values(value)]
    if isinstance(node, list):
        return [v for value in node for v in uses_values(value)]
    return []


class Ranges(unittest.TestCase):
    def test_versions_of_tags(self) -> None:
        self.assertEqual(aa.version_of("v7.0.1"), "7.0.1")
        self.assertEqual(aa.version_of("1.14"), "1.14")
        self.assertEqual(aa.version_of("lint-v0.20.3.1"), "0.20.3.1")
        self.assertEqual(aa.version_of("v2.0.0-rc.1"), "2.0.0-rc.1")
        self.assertIsNone(aa.version_of("main"))
        self.assertIsNone(aa.version_of("release"))

    def test_the_comparator(self) -> None:
        self.assertEqual(aa.compare("4", "4.0.0"), 0)
        self.assertEqual(aa.compare("4.0.10", "4.0.9"), 1)
        self.assertEqual(aa.compare("1.2.3-rc.1", "1.2.3"), -1)
        self.assertEqual(aa.compare("1.2.3", "1.2.3-rc.1"), 1)
        self.assertEqual(aa.compare("0.20.3.1", "0.20.3"), 1)

    def test_range_cases(self) -> None:
        cases = [
            ("4.0.1", "< 4.0.2", True), ("4.0.2", "< 4.0.2", False),
            ("1.1", ">= 1.0, < 1.2.3", True), ("1.2.3", ">= 1.0, < 1.2.3", False), ("0.9", ">= 1.0, < 1.2.3", False),
            ("2.1.0", "= 2.1.0", True), ("2.1.1", "= 2.1.0", False), ("2.1", "2.1.0", True),
            ("1.2", "<= 1.2", True), ("1.2.1", "<= 1.2", False), ("2", "> 1", True), ("1.0.0", "> 1", False),
            ("7.0.1", "<=7.0.1", True), ("7.0.1", ">= v7.0.0", True),
            ("0.20.3.1", "< 0.20.4", True),
        ]
        for version, spec, expected in cases:
            with self.subTest(version=version, spec=spec):
                self.assertIs(aa.in_range(version, spec), expected)

    def test_an_unreadable_range_raises(self) -> None:
        for spec in ("", "< ", "~> 1.2", ">= 1.0,", "< one", "<< 1"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                aa.in_range("1.0", spec)


class Tags(unittest.TestCase):
    def pin(self, tag: str = "v1.2.3", sha: str = A) -> aa.Pin:
        return aa.Pin("w.yml", 1, "o/r", "o/r", sha, tag)

    def test_a_lightweight_tag_at_the_pin(self) -> None:
        self.assertEqual(aa.check_one(FakeApi(clean_api()), self.pin()), ([], None))

    def test_an_annotated_tag_is_peeled_to_its_commit(self) -> None:
        api = clean_api()
        api[refs_url("o/r", "v1.2.3")] = [ref("v1.2.3", T, "tag")]
        api[tag_url("o/r", T)] = {"object": {"type": "commit", "sha": A.upper()}}
        self.assertEqual(aa.check_one(FakeApi(api), self.pin()), ([], None))
        # a tag of a tag
        api[tag_url("o/r", T)] = {"object": {"type": "tag", "sha": "d" * 40}}
        api[tag_url("o/r", "d" * 40)] = {"object": {"type": "commit", "sha": A}}
        self.assertEqual(aa.check_one(FakeApi(api), self.pin()), ([], None))

    def test_a_tag_elsewhere_or_missing_disagrees(self) -> None:
        api = clean_api()
        api[refs_url("o/r", "v1.2.3")] = [ref("v1.2.3", T, "tag")]
        api[tag_url("o/r", T)] = {"object": {"type": "commit", "sha": B}}
        problems, error = aa.check_one(FakeApi(api), self.pin())
        self.assertIsNone(error)
        self.assertEqual([k for k, _ in problems], ["pin and comment disagree"])
        self.assertIn(B, problems[0][1])
        # only a longer tag of the same prefix: the exact one does not exist
        api[refs_url("o/r", "v1.2.3")] = [ref("v1.2.30", A)]
        problems, _ = aa.check_one(FakeApi(api), self.pin())
        self.assertEqual(problems, [("pin and comment disagree", "tag `v1.2.3` does not exist in o/r")])

    def test_a_tag_that_is_no_version(self) -> None:
        api = {refs_url("o/r", "stable"): [ref("stable", A)]}
        problems, error = aa.check_one(FakeApi(api), self.pin("stable"))
        self.assertEqual(([k for k, _ in problems], error), (["comment is not a version"], None))


class Advisories(unittest.TestCase):
    def test_a_hit_by_affects(self) -> None:
        api = clean_api()
        api[aa.advisories_url("o/r", "1.2.3")] = [advisory(GHSA1, "< 1.2.4")]
        api[aa.advisories_url("o/r", None)] = [advisory(GHSA1, "< 1.2.4")]
        problems, _ = aa.check_one(FakeApi(api), aa.Pin("w.yml", 1, "o/r", "o/r", A, "v1.2.3"))
        self.assertEqual(len(problems), 1)
        kind, detail = problems[0]
        self.assertEqual(kind, "advisory")
        for part in (GHSA1, "severity high", "`< 1.2.4`", "first patched `1.2.4`", "affects and range", "https://github.com/advisories/" + GHSA1):
            self.assertIn(part, detail)

    def test_a_hit_by_affects_alone_is_kept(self) -> None:
        api = clean_api()
        api[aa.advisories_url("o/r", "1.2.3")] = [advisory(GHSA1, ">= 2.0")]
        problems, _ = aa.check_one(FakeApi(api), aa.Pin("w.yml", 1, "o/r", "o/r", A, "v1.2.3"))
        self.assertEqual(len(problems), 1)
        self.assertIn("found by affects", problems[0][1])

    def test_a_hit_only_by_the_range_here(self) -> None:
        api = clean_api()
        api[aa.advisories_url("o/r", None)] = [
            advisory(GHSA1, ">= 1.0, < 1.2.4", None),
            advisory(GHSA2, ">= 2.0, < 2.1"),  # another version
            advisory("GHSA-8888-9999-cccc", "< 9", withdrawn_at="2026-01-01T00:00:00Z"),
            advisory("GHSA-8888-9999-fffff", "< 9", name="o/other"),  # another package
        ]
        problems, _ = aa.check_one(FakeApi(api), aa.Pin("w.yml", 1, "o/r", "o/r", A, "v1.2.3"))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(GHSA1, problems[0][1])
        self.assertIn("first patched `none`", problems[0][1])
        self.assertIn("found by range", problems[0][1])

    def test_a_path_action_is_checked_as_its_repository_and_matches_both_names(self) -> None:
        api = clean_api()
        api[aa.advisories_url("o/r", None)] = [advisory(GHSA1, "< 2", name="o/r/sub")]
        problems, _ = aa.check_one(FakeApi(api), aa.Pin("w.yml", 1, "o/r/sub", "o/r", A, "v1.2.3"))
        self.assertEqual(len(problems), 1)

    def test_an_unreadable_range_counts_as_affecting(self) -> None:
        api = clean_api()
        api[aa.advisories_url("o/r", None)] = [advisory(GHSA1, "~> 1.2")]
        problems, _ = aa.check_one(FakeApi(api), aa.Pin("w.yml", 1, "o/r", "o/r", A, "v1.2.3"))
        self.assertEqual(len(problems), 1)
        self.assertIn("(unreadable range)", problems[0][1])

    def test_paging_follows_next(self) -> None:
        url = aa.advisories_url("o/r", None)
        second = API + "/advisories?after=x"
        api = clean_api()
        api[url] = ([advisory(GHSA1, ">= 5")], second)
        api[second] = ([advisory(GHSA2, "< 2")], None)
        fake = FakeApi(api)
        problems, _ = aa.check_one(fake, aa.Pin("w.yml", 1, "o/r", "o/r", A, "v1.2.3"))
        self.assertIn(second, fake.calls)
        self.assertEqual(len(problems), 1)
        self.assertIn(GHSA2, problems[0][1])

    def test_next_page_stays_on_the_api(self) -> None:
        self.assertEqual(aa.next_page('<%s/advisories?after=x>; rel="next", <%s/x>; rel="last"' % (API, API)), API + "/advisories?after=x")
        self.assertIsNone(aa.next_page('<https://example.com/advisories?after=x>; rel="next"'))
        self.assertIsNone(aa.next_page(""))

    def test_an_unreadable_id_and_severity_are_not_copied(self) -> None:
        api = clean_api()
        api[aa.advisories_url("o/r", None)] = [{**advisory("@someone hi", "< 2"), "severity": "@x"}]
        problems, _ = aa.check_one(FakeApi(api), aa.Pin("w.yml", 1, "o/r", "o/r", A, "v1.2.3"))
        self.assertNotIn("@", problems[0][1])
        self.assertIn("severity unknown", problems[0][1])


class Errors(unittest.TestCase):
    def test_an_api_error_is_could_not_run_never_clean(self) -> None:
        root = tree({"w.yml": WORKFLOW})
        try:
            for answer in (aa.CheckError("HTTP 403 (rate limit)"), {"message": "not a list"}):
                api = clean_api()
                api[aa.advisories_url("o/r", "1.2.3")] = answer
                with self.subTest(answer=answer):
                    result = aa.check(root, FakeApi(api), None)
                    self.assertEqual(result.exit_code(), aa.COULD_NOT_RUN)
                    self.assertEqual(len(result.errors), 1)
                    self.assertIn("The check could not run", aa.report(result))
                    self.assertIn("**Result:** the check could not run.", aa.report(result))
        finally:
            shutil.rmtree(root)

    def test_the_urllib_layer_maps_every_failure_to_check_error(self) -> None:
        fetch = aa.urllib_fetch("tok", 3.0)
        rate = urllib.error.HTTPError("u", 403, "Forbidden", {"X-RateLimit-Remaining": "0"}, None)  # type: ignore[arg-type]
        for error, text in (
            (rate, "HTTP 403 (rate limit)"),
            (urllib.error.HTTPError("u", 500, "x", {}, None), "HTTP 500"),  # type: ignore[arg-type]
            (urllib.error.URLError("down"), "no answer"),
            (TimeoutError("slow"), "no answer"),
        ):
            with self.subTest(error=error), mock.patch("urllib.request.urlopen", side_effect=error):
                with self.assertRaises(aa.CheckError) as caught:
                    fetch(API + "/x")
                self.assertIn(text, str(caught.exception))

    def test_the_urllib_layer_sends_the_headers_and_the_timeout(self) -> None:
        seen: dict[str, Any] = {}

        class Response(io.BytesIO):
            headers = {"Link": '<%s/next>; rel="next"' % API}

        def urlopen(request: Any, timeout: float) -> Any:
            seen.update(headers=dict(request.header_items()), timeout=timeout)
            return Response(b"[1]")

        with mock.patch("urllib.request.urlopen", urlopen):
            self.assertEqual(aa.urllib_fetch("tok", 7.0)(API + "/x"), ([1], API + "/next"))
        self.assertEqual(seen["timeout"], 7.0)
        self.assertEqual(seen["headers"]["Authorization"], "Bearer tok")
        self.assertEqual(seen["headers"]["Accept"], "application/vnd.github+json")
        self.assertEqual(seen["headers"]["X-github-api-version"], aa.API_VERSION)
        with mock.patch("urllib.request.urlopen", lambda r, timeout: Response(b"<html>")):
            with self.assertRaises(aa.CheckError):
                aa.urllib_fetch(None, 7.0)(API + "/x")


DIFF = """\
diff --git a/.github/workflows/a.yml b/.github/workflows/a.yml
--- a/.github/workflows/a.yml
+++ b/.github/workflows/a.yml
@@ -4 +4 @@ jobs:
-      - uses: o/r@old # v1.2.2
+      - uses: o/r@new # v1.2.3
@@ -9,0 +10,2 @@
+      - run: a
+      - run: b
@@ -20,3 +21,0 @@
-gone
diff --git a/.github/workflows/old.yml b/.github/workflows/old.yml
--- a/.github/workflows/old.yml
+++ /dev/null
@@ -1,3 +0,0 @@
-x
"""


class Touched(unittest.TestCase):
    def test_changed_lines(self) -> None:
        self.assertEqual(aa.changed_lines(DIFF), {(".github/workflows/a.yml", n) for n in (4, 10, 11)})

    def test_touched_and_untouched_findings(self) -> None:
        root = tree({"w.yml": WORKFLOW})
        try:
            api = clean_api()
            api[aa.advisories_url("o/r", "1.2.3")] = [advisory(GHSA1, "< 1.2.4")]
            touched = aa.check(root, FakeApi(api), {(".github/workflows/w.yml", 6)})
            self.assertEqual([(f.pin.line, f.touched) for f in touched.findings], [(4, False), (6, True)])
            self.assertEqual(touched.exit_code(), aa.FINDINGS)
            self.assertIn("(touched)", aa.report(touched))
            untouched = aa.check(root, FakeApi(api), {(".github/workflows/w.yml", 5)})
            self.assertEqual(untouched.exit_code(), aa.UNTOUCHED_ONLY)
            self.assertIn("(not touched by this change)", aa.report(untouched))
            self.assertTrue(all(line.startswith("::warning ") for line in aa.annotations(untouched)))
            # daily: every finding counts
            daily = aa.check(root, FakeApi(api), None)
            self.assertEqual(daily.exit_code(), aa.FINDINGS)
            self.assertTrue(all(line.startswith("::error ") for line in aa.annotations(daily)))
            # one check per distinct pin, however many lines use it
            fake = FakeApi(api)
            aa.check(root, fake, None)
            self.assertEqual(len(fake.calls), 3)
        finally:
            shutil.rmtree(root)

    def test_exit_codes_per_mode(self) -> None:
        root = tree({"w.yml": WORKFLOW}, {"x": "runs:\n  steps:\n    - uses: o/q@%s # v2.0.0\n" % B})
        try:
            api = {**clean_api(), **clean_api("o/q", "v2.0.0", B, "2.0.0")}
            q = ".github/actions/x/action.yml"
            self.assertEqual(aa.check(root, FakeApi(api), None).exit_code(), aa.CLEAN)
            self.assertEqual(aa.check(root, FakeApi(api), set()).exit_code(), aa.CLEAN)
            broken = {**api, aa.advisories_url("o/q", None): aa.CheckError("HTTP 502")}
            self.assertEqual(aa.check(root, FakeApi(broken), None).exit_code(), aa.COULD_NOT_RUN)
            self.assertEqual(aa.check(root, FakeApi(broken), set()).exit_code(), aa.COULD_NOT_RUN)
            hit = {**api, aa.advisories_url("o/r", "1.2.3"): [advisory(GHSA1, "< 2")]}
            both = {**hit, aa.advisories_url("o/q", None): aa.CheckError("HTTP 502")}
            # daily: a finding beside an error is 1, and the report says both
            result = aa.check(root, FakeApi(both), None)
            self.assertEqual(result.exit_code(), aa.FINDINGS)
            self.assertIn("### The check could not run", aa.report(result))
            # pull request: an error beside untouched findings is 2, beside a touched one 1
            self.assertEqual(aa.check(root, FakeApi(both), set()).exit_code(), aa.COULD_NOT_RUN)
            self.assertEqual(aa.check(root, FakeApi(both), {(".github/workflows/w.yml", 4)}).exit_code(), aa.FINDINGS)
            # a finding the file alone gives (a bare SHA in the composite action) needs no API
            (root / q).write_text("runs:\n  steps:\n    - uses: o/q@%s\n" % B, encoding="utf-8")
            self.assertEqual(aa.check(root, FakeApi(api), {(q, 3)}).exit_code(), aa.FINDINGS)
            self.assertEqual(aa.check(root, FakeApi(api), set()).exit_code(), aa.UNTOUCHED_ONLY)
        finally:
            shutil.rmtree(root)


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class Main(unittest.TestCase):
    def git(self, root: Path, *args: str) -> str:
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@example.com", "HOME": str(root), "PATH": "/usr/bin:/bin"}
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, env=env, check=True)
        return done.stdout.strip()

    def run_main(self, root: Path, args: list[str], api: dict[str, Any]) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = aa.main(args, fetch=FakeApi(api), root=root)
        return code, out.getvalue()

    def test_main_with_a_diff_a_report_and_annotations(self) -> None:
        root = tree({"w.yml": WORKFLOW.replace(" # v1.2.3", " # v1.2.2", 1)})
        try:
            self.git(root, "init", "-q")
            self.git(root, "add", ".")
            self.git(root, "commit", "-q", "-m", "base")
            base = self.git(root, "rev-parse", "HEAD")
            (root / ".github/workflows/w.yml").write_text(WORKFLOW, encoding="utf-8")
            self.git(root, "commit", "-q", "-am", "bump")
            api = clean_api()
            api[aa.advisories_url("o/r", "1.2.3")] = [advisory(GHSA1, "< 2")]
            report = root / "report.md"
            code, out = self.run_main(root, ["--changed-from", base, "--report", str(report)], api)
            self.assertEqual(code, aa.FINDINGS, out)
            self.assertIn("::error file=.github/workflows/w.yml,line=4::", out)
            self.assertIn("::warning file=.github/workflows/w.yml,line=6::", out)
            self.assertEqual(report.read_text(encoding="utf-8") + "\n", out.split("::")[0])
            # a base git does not know: could not run, nothing called clean
            code, out = self.run_main(root, ["--changed-from", "f" * 40], api)
            self.assertEqual(code, aa.COULD_NOT_RUN)
            self.assertIn("git diff", out)
            # daily
            self.assertEqual(self.run_main(root, [], api)[0], aa.FINDINGS)
            self.assertEqual(self.run_main(root, [], clean_api())[0], aa.CLEAN)
        finally:
            shutil.rmtree(root)


if __name__ == "__main__":
    unittest.main()
