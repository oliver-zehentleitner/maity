"""tools/action_advisories.py, without the network: a stand-in answers every API call from fixtures.

    python3 -m unittest discover -s tools -p 'test_action_advisories.py'
"""

from __future__ import annotations

import contextlib
import email.message
import io
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import urllib.response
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
            "  - uses: o/r@%s#v1\n"  # no whitespace before `#`: part of the value, as in YAML
        ) % (A, A, A[:39], A)
        _, findings = aa.parse_pins("w.yml", text)
        self.assertEqual(
            [(f.pin.line, f.kind) for f in findings],
            [(1, "no version comment"), (2, "no version comment"), (3, "not pinned by commit SHA"), (4, "not pinned by commit SHA"),
             (5, "not an owner/repo@ref reference"), (6, "not pinned by commit SHA")],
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
        # bytes, as the tool reads them: text mode would turn a lone CR into a line break (re's ^ is LF only)
        lines = sum(len(loose.findall(aa.decode(path.read_bytes()))) for path in aa.files(aa.ROOT))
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
        cases = {
            "v7.0.1": "7.0.1", "1.14": "1.14", "lint-v0.20.3.1": "0.20.3.1", "v2.0.0-rc.1": "2.0.0-rc.1",
            # a tag that starts with a version is read whole, never after a later `-`
            "v2.0.0-1": "2.0.0-1", "v2.0.0-0.3.7": "2.0.0-0.3.7", "v1.0.0-alpha-1": "1.0.0-alpha-1", "v2.0.0-v1": "2.0.0-v1",
            # no version at the start and no `-v`: none, so a finding instead of a wrong number
            "pkg-1.0.0-1": None, "main": None, "release": None,
        }
        for tag, version in cases.items():
            with self.subTest(tag=tag):
                self.assertEqual(aa.version_of(tag), version)

    def test_the_comparator(self) -> None:
        self.assertEqual(aa.compare("4", "4.0.0"), 0)
        self.assertEqual(aa.compare("4.0.10", "4.0.9"), 1)
        self.assertEqual(aa.compare("1.2.3-rc.1", "1.2.3"), -1)
        self.assertEqual(aa.compare("1.2.3", "1.2.3-rc.1"), 1)
        self.assertEqual(aa.compare("0.20.3.1", "0.20.3"), 1)
        self.assertEqual(aa.compare("1.0.0-rc.2", "1.0.0-rc.10"), -1)
        self.assertEqual(aa.compare("1.0.0-beta.2", "1.0.0-beta.10"), -1)
        self.assertEqual(aa.compare("1.0.0-rc.1", "1.0.0-rc.1"), 0)

    def test_semver_precedence_of_pre_releases(self) -> None:
        order = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11",
                 "1.0.0-rc.1", "1.0.0"]
        for i, a in enumerate(order):
            for j, b in enumerate(order):
                with self.subTest(a=a, b=b):
                    self.assertEqual(aa.compare(a, b), (i > j) - (i < j))
        self.assertTrue(aa.in_range("2.0.0-rc.2", "< 2.0.0-rc.10"))
        self.assertTrue(aa.in_range("1.0.0-alpha-1", ">= 1.0.0-alpha, < 1.0.0"))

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
        self.assertEqual(problems, [("pin and comment disagree", "tag `v1.2.3` does not exist in `o/r`")])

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
        api[aa.advisories_url("o/r/sub", "1.2.3")] = []
        api[aa.advisories_url("o/r/sub", None)] = []
        api[aa.advisories_url("o/r", None)] = [advisory(GHSA1, "< 2", name="o/r/sub")]
        problems, _ = aa.check_one(FakeApi(api), aa.Pin("w.yml", 1, "o/r/sub", "o/r", A, "v1.2.3"))
        self.assertEqual(len(problems), 1)

    def test_a_path_action_is_also_asked_for_by_its_full_name(self) -> None:
        api = clean_api()
        api[aa.advisories_url("o/r/sub", "1.2.3")] = [advisory(GHSA1, ">= 9", name="o/r/sub")]
        api[aa.advisories_url("o/r/sub", None)] = []
        fake = FakeApi(api)
        problems, _ = aa.check_one(fake, aa.Pin("w.yml", 1, "o/r/sub", "o/r", A, "v1.2.3"))
        self.assertEqual(len(problems), 1)
        self.assertIn("found by affects", problems[0][1])
        self.assertIn(aa.advisories_url("o/r/sub", "1.2.3"), fake.calls)

    def test_an_advisory_that_is_no_object_is_an_error(self) -> None:
        api = clean_api()
        api[aa.advisories_url("o/r", None)] = ["GHSA-2222-3333-4444"]
        problems, error = aa.check_one(FakeApi(api), aa.Pin("w.yml", 1, "o/r", "o/r", A, "v1.2.3"))
        self.assertEqual(problems, [])
        self.assertIn("no object", error or "")

    def test_the_report_puts_outside_values_in_code_spans_and_the_issue_text_is_capped(self) -> None:
        pin = aa.Pin(".github/workflows/w.yml", 4, "o/r", "o/r", A, "v1")
        result = aa.Result(pins=[pin], findings=[aa.Finding(pin, "pin and comment disagree", "tag `v1` does not exist in `o/r`")],
                           errors=["o/r@v1 (aaaa): HTTP 500 for https://api.github.com/x?affects=o/r@1"])
        text = aa.report(result)
        self.assertIn("- `o/r@v1 (aaaa): HTTP 500 for https://api.github.com/x?affects=o/r@1`", text)
        self.assertIn("- `.github/workflows/w.yml:4`", text)
        many = aa.Result(pins=[pin], findings=[aa.Finding(pin, "advisory", "x" * 100)] * 1000)
        full = aa.report(many)
        self.assertGreater(len(full), aa.REPORT_LIMIT)
        self.assertLess(len(aa.capped(full)), aa.REPORT_LIMIT + 200)
        self.assertIn("cut at 60000 characters", aa.capped(full))
        self.assertEqual(aa.capped(text), text)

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
        rate = urllib.error.HTTPError("u", 403, "Forbidden", {"X-RateLimit-Remaining": "0"}, None)  # type: ignore[arg-type]
        for error, text in (
            (rate, "HTTP 403 (rate limit)"),
            (urllib.error.HTTPError("u", 500, "x", {}, None), "HTTP 500"),  # type: ignore[arg-type]
            (urllib.error.URLError("down"), "no answer"),
            (TimeoutError("slow"), "no answer"),
        ):
            opener = mock.Mock()
            opener.open.side_effect = error
            with self.subTest(error=error), self.assertRaises(aa.CheckError) as caught:
                aa.urllib_fetch("tok", 3.0, opener)(API + "/x")
            self.assertIn(text, str(caught.exception))

    def test_the_urllib_layer_sends_the_headers_and_the_timeout(self) -> None:
        seen: dict[str, Any] = {}

        class Response(io.BytesIO):
            headers = {"Link": '<%s/next>; rel="next"' % API}

        def open_(request: Any, timeout: float) -> Any:
            seen.update(headers=dict(request.header_items()), timeout=timeout)
            return Response(b"[1]")

        self.assertEqual(aa.urllib_fetch("tok", 7.0, mock.Mock(open=open_))(API + "/x"), ([1], API + "/next"))
        self.assertEqual(seen["timeout"], 7.0)
        self.assertEqual(seen["headers"]["Authorization"], "Bearer tok")
        self.assertEqual(seen["headers"]["Accept"], "application/vnd.github+json")
        self.assertEqual(seen["headers"]["X-github-api-version"], aa.API_VERSION)
        with self.assertRaises(aa.CheckError):
            aa.urllib_fetch(None, 7.0, mock.Mock(open=lambda r, timeout: Response(b"<html>")))(API + "/x")


class FakeHttps(urllib.request.HTTPSHandler):
    """A stand-in for the network under urllib's own redirect handling: each URL answers from `routes`
    with (status, Location or None, body), and every request's URL and Authorization are recorded."""

    def __init__(self, routes: dict[str, tuple[int, str | None, bytes]]) -> None:
        super().__init__()
        self.routes = routes
        self.seen: list[tuple[str, str | None]] = []

    def https_open(self, req: Any) -> Any:
        self.seen.append((req.full_url, req.get_header("Authorization")))
        status, location, body = self.routes[req.full_url]
        headers = email.message.Message()
        if location:
            headers["Location"] = location
        response = urllib.response.addinfourl(io.BytesIO(body), headers, req.full_url, status)
        response.msg = "x"  # type: ignore[attr-defined]
        return response


class Redirects(unittest.TestCase):
    def fetch(self, routes: dict[str, tuple[int, str | None, bytes]]) -> tuple[Any, FakeHttps]:
        net = FakeHttps(routes)
        opener = urllib.request.build_opener(aa.ApiOnlyRedirect, net)
        return aa.urllib_fetch("tok", 3.0, opener), net

    def test_a_redirect_off_the_api_is_refused_and_the_token_stays(self) -> None:
        for target in ("https://elsewhere.example/x", "https://api.github.com.example/x", "http://api.github.com/x", "//elsewhere.example/x"):
            with self.subTest(target=target):
                fetch, net = self.fetch({API + "/a": (302, target, b""), "https://elsewhere.example/x": (200, None, b"[]")})
                with self.assertRaises(aa.CheckError) as caught:
                    fetch(API + "/a")
                self.assertIn("redirect off the API", str(caught.exception))
                self.assertEqual(net.seen, [(API + "/a", "Bearer tok")])

    def test_a_redirect_within_the_api_keeps_the_token(self) -> None:
        fetch, net = self.fetch({API + "/a": (301, API + "/b", b""), API + "/b": (200, None, b"[2]")})
        self.assertEqual(fetch(API + "/a"), ([2], None))
        self.assertEqual(net.seen, [(API + "/a", "Bearer tok"), (API + "/b", "Bearer tok")])

    def test_the_default_opener_refuses_too(self) -> None:
        opener = urllib.request.build_opener(aa.ApiOnlyRedirect)
        self.assertTrue(any(isinstance(h, aa.ApiOnlyRedirect) for h in opener.handlers))
        self.assertFalse(any(type(h) is urllib.request.HTTPRedirectHandler for h in opener.handlers))


class PathSegments(unittest.TestCase):
    def test_dot_segments_are_no_owner_repo_or_tag(self) -> None:
        text = "  - uses: ../r@%s # v1\n  - uses: o/..@%s # v1\n  - uses: o/r@%s # ../v1\n  - uses: o/r@%s # v1/./x\n" % (A, A, A, A)
        pins, findings = aa.parse_pins("w.yml", text)
        self.assertEqual([(f.pin.line, f.kind) for f in findings],
                         [(1, "not an owner/repo@ref reference"), (2, "not an owner/repo@ref reference"),
                          (3, "no version comment"), (4, "no version comment")])
        self.assertEqual(len(pins), 2)
        with self.assertRaises(aa.CheckError):
            aa.tag_commit(FakeApi({}), "o/r", "..")

    def test_the_peeled_object_must_have_a_sha_and_a_known_type(self) -> None:
        for obj in ({"type": "tag", "sha": "../../x"}, {"type": "tag", "sha": "a" * 39}, {"type": "weird", "sha": T}, {"type": "tag"}):
            with self.subTest(obj=obj):
                api = {refs_url("o/r", "v1"): [{"ref": "refs/tags/v1", "object": obj}]}
                with self.assertRaises(aa.CheckError):
                    aa.tag_commit(FakeApi(api), "o/r", "v1")


W = ".github/workflows/w.yml"


class Touched(unittest.TestCase):
    def test_lines_are_split_on_lf_only(self) -> None:
        mixed = "b\rc\x0bd\x0ce\x1cf\x85g\N{LINE SEPARATOR}h\N{PARAGRAPH SEPARATOR}i"
        self.assertEqual(aa.lf_lines("a\r\n" + mixed + "\nj"), ["a", mixed, "j"])
        self.assertEqual(aa.lf_lines("a\n\n"), ["a", ""])
        self.assertEqual(aa.lf_lines(""), [])
        # a `uses:` after another break inside a line is found, at git's line
        pins, _ = aa.parse_pins("w.yml", "x: 1\r  - uses: o/r@%s # v1\nb\N{LINE SEPARATOR}  - uses: o/q@%s # v2\r\n" % (A, B))
        self.assertEqual([(p.line, p.action, p.tag) for p in pins], [(1, "o/r", "v1"), (2, "o/q", "v2")])

    def test_identities_count_copies(self) -> None:
        base = {W: WORKFLOW.replace("      - name: x\n        uses: o/r@%s # v1.2.3\n" % A, "")}
        self.assertEqual(aa.touched_identities({W: WORKFLOW}, base), {(W, "o/r", A, "v1.2.3")})
        self.assertEqual(aa.touched_identities({W: WORKFLOW}, {W: WORKFLOW}), set())
        self.assertEqual(aa.touched_identities(base, {W: WORKFLOW}), set())  # a removed copy touches nothing

    def test_touched_and_untouched_findings(self) -> None:
        root = tree({"w.yml": WORKFLOW})
        try:
            api = clean_api()
            api[aa.advisories_url("o/r", "1.2.3")] = [advisory(GHSA1, "< 1.2.4")]
            touched = aa.check(root, FakeApi(api), {(W, "o/r", A, "v1.2.3")})
            self.assertEqual([(f.pin.line, f.touched) for f in touched.findings], [(4, True), (6, True)])
            self.assertEqual(touched.exit_code(), aa.FINDINGS)
            self.assertIn("(touched)", aa.report(touched))
            untouched = aa.check(root, FakeApi(api), {(W, "o/r", B, "v1.2.3")})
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
            self.assertEqual(aa.check(root, FakeApi(both), {(W, "o/r", A, "v1.2.3")}).exit_code(), aa.FINDINGS)
            # a finding the file alone gives (a bare SHA in the composite action) needs no API
            (root / q).write_text("runs:\n  steps:\n    - uses: o/q@%s\n" % B, encoding="utf-8")
            self.assertEqual(aa.check(root, FakeApi(api), {(q, "o/q", B, None)}).exit_code(), aa.FINDINGS)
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
            # line 4 is the changed one; line 6 is the same pin, now held twice where the base held it once
            self.assertIn("::error file=.github/workflows/w.yml,line=4::", out)
            self.assertIn("::error file=.github/workflows/w.yml,line=6::", out)
            self.assertEqual(report.read_text(encoding="utf-8") + "\n", out.split("::")[0])
            # a base git does not know: could not run, nothing called clean
            code, out = self.run_main(root, ["--changed-from", "f" * 40], api)
            self.assertEqual(code, aa.COULD_NOT_RUN)
            self.assertIn("git ls-tree", out)
            # daily
            self.assertEqual(self.run_main(root, [], api)[0], aa.FINDINGS)
            self.assertEqual(self.run_main(root, [], clean_api())[0], aa.CLEAN)
        finally:
            shutil.rmtree(root)

    def test_a_touched_pin_in_a_file_with_a_non_ascii_name(self) -> None:
        name = "ä x.yml"
        root = tree({name: WORKFLOW.replace(" # v1.2.3", " # v1.2.2", 1)})
        try:
            self.git(root, "init", "-q")
            self.git(root, "-c", "core.quotepath=true", "add", ".")
            self.git(root, "commit", "-q", "-m", "base")
            base = self.git(root, "rev-parse", "HEAD")
            (root / ".github/workflows" / name).write_text(WORKFLOW, encoding="utf-8")
            self.git(root, "commit", "-q", "-am", "bump")
            api = clean_api()
            api[aa.advisories_url("o/r", "1.2.3")] = [advisory(GHSA1, "< 2")]
            code, out = self.run_main(root, ["--changed-from", base], api)
            self.assertEqual(code, aa.FINDINGS, out)
            self.assertIn("(touched)", out)
        finally:
            shutil.rmtree(root)


def git(root: Path, *args: str) -> str:
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "HOME": str(root), "PATH": "/usr/bin:/bin"}
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, env=env, check=True)
    return done.stdout.strip()


ONE = "jobs:\n  a:\n    steps:\n      - uses: o/r@%s # v1.2.3\n" % A  # the pin on line 4


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class TreeCompare(unittest.TestCase):
    """--changed-from through real git: the base commit holds `base`, HEAD holds `head` (name -> bytes,
    under .github/workflows/; None deletes). The result is every finding's (file, line, touched)."""

    def run_case(self, base: dict[str, bytes], head: dict[str, bytes | None],
                 vulnerable: tuple[str, ...] = ("o/r", "o/q")) -> tuple[int, list[tuple[str, int, bool]]]:
        """(exit code, (file, line, touched) per annotation); self.actions keeps (file, line, action, touched)."""
        root = Path(tempfile.mkdtemp())
        try:
            folder = root / ".github/workflows"
            folder.mkdir(parents=True)
            git(root, "init", "-q")
            for name, data in base.items():
                (folder / name).write_bytes(data)
            git(root, "add", "-A")
            git(root, "commit", "-q", "--allow-empty", "-m", "base")
            rev = git(root, "rev-parse", "HEAD")
            for name, content in head.items():
                if content is None:
                    (folder / name).unlink()
                else:
                    (folder / name).write_bytes(content)
            git(root, "add", "-A")
            git(root, "commit", "-q", "--allow-empty", "-m", "head")
            # every pin of a vulnerable repository has an advisory, so every such pin is a finding; tags are at A
            api: dict[str, Any] = {}
            for repo in ("o/r", "o/q"):
                for tag, version in (("v1.2.3", "1.2.3"), ("v1.2.4", "1.2.4")):
                    api[refs_url(repo, tag)] = [ref(tag, A)]
                    api[aa.advisories_url(repo, version)] = [advisory(GHSA1, "< 9", name=repo)] if repo in vulnerable else []
                api[aa.advisories_url(repo, None)] = []
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = aa.main(["--changed-from", rev], fetch=FakeApi(api), root=root)
            # what the run says, from its annotations alone: an error on a touched pin, a warning on another
            marks = re.findall(r"(?m)^::(error|warning) file=\.github/workflows/(.*?),line=(\d+)::(\S+)", out.getvalue())
            self.actions = sorted({(name, int(line), action, level == "error") for level, name, line, action in marks})
            return code, sorted({(name, int(line), level == "error") for level, name, line, _ in marks})
        finally:
            shutil.rmtree(root)

    def test_an_added_pin(self) -> None:
        added = ONE + "      - uses: o/q@%s # v1.2.3\n" % A
        self.assertEqual(self.run_case({"w.yml": ONE.encode()}, {"w.yml": added.encode()}),
                         (aa.FINDINGS, [("w.yml", 4, False), ("w.yml", 5, True)]))

    def test_a_changed_sha_and_a_changed_comment(self) -> None:
        for new in (ONE.replace(A, B), ONE.replace("v1.2.3", "v1.2.4")):
            with self.subTest(new=new):
                code, seen = self.run_case({"w.yml": ONE.encode()}, {"w.yml": new.encode()})
                self.assertEqual(code, aa.FINDINGS)
                self.assertIn(("w.yml", 4, True), seen)

    def test_a_moved_line_is_untouched(self) -> None:
        moved = ONE.replace("    steps:\n", "    env:\n      X: 1\n    steps:\n")
        self.assertEqual(self.run_case({"w.yml": ONE.encode()}, {"w.yml": moved.encode()}),
                         (aa.UNTOUCHED_ONLY, [("w.yml", 6, False)]))

    def test_a_copy_of_a_line_is_touched(self) -> None:
        twice = ONE + "      - uses: o/r@%s # v1.2.3\n" % A
        self.assertEqual(self.run_case({"w.yml": ONE.encode()}, {"w.yml": twice.encode()}),
                         (aa.FINDINGS, [("w.yml", 4, True), ("w.yml", 5, True)]))

    def test_a_renamed_and_a_deleted_file(self) -> None:
        self.assertEqual(self.run_case({"w.yml": ONE.encode()}, {"w.yml": None, "x.yml": ONE.encode()}),
                         (aa.FINDINGS, [("x.yml", 4, True)]))
        self.assertEqual(self.run_case({"w.yml": ONE.encode(), "d.yml": ONE.encode()}, {"d.yml": None}),
                         (aa.UNTOUCHED_ONLY, [("w.yml", 4, False)]))

    def test_names_with_a_space_and_a_quote_or_a_backslash(self) -> None:
        # git quotes such a name in a diff and ends its `+++ ` line with a tab (the round 2 finding)
        for name in ('a "b.yml', "a \\b.yml", "\u00e4 x.yml"):
            with self.subTest(name=name):
                code, seen = self.run_case({name: ONE.encode()}, {name: ONE.replace(A, B).encode()})
                self.assertEqual((code, seen), (aa.FINDINGS, [(name, 4, True)]))

    def test_a_lone_cr_above_a_touched_pin(self) -> None:
        # one line for git, two for str.splitlines and universal newlines (the round 2 finding)
        # the line with the lone CR is a finding of its own, untouched: the base holds it
        old = ONE.replace("  a:\n", "  a:\r    x: 1\n")
        new = old.replace(A, B)
        self.assertEqual(self.run_case({"w.yml": old.encode()}, {"w.yml": new.encode()}),
                         (aa.FINDINGS, [("w.yml", 2, False), ("w.yml", 4, True)]))

    def test_other_breaks_in_a_line(self) -> None:
        # U+2028 and U+0085 are a break finding of their own (untouched here); FF and U+001E are none
        for mark, extra in (("\u2028", [("w.yml", 2, False)]), ("\x85", [("w.yml", 2, False)]), ("\x0c", []), ("\x1e", [])):
            with self.subTest(mark=repr(mark)):
                old = ONE.replace("  a:\n", "  a: # %s note\n" % mark)
                code, seen = self.run_case({"w.yml": old.encode()}, {"w.yml": old.replace(A, B).encode()})
                self.assertEqual((code, seen), (aa.FINDINGS, extra + [("w.yml", 4, True)]))

    # Two `uses:` on one LF line, split by a lone CR: each counts once (the round 3 finding). On
    # 3ff76787 the later one overwrote the earlier and every case below ended in exit 3.
    def test_an_added_pin_before_a_clean_pin_on_one_line(self) -> None:
        base = "jobs:\n  a:\n    steps:\n      - uses: o/q@%s # v1.2.3\n" % A
        head = base.replace("      - uses: o/q", "      - uses: o/r@%s # v1.2.3\r      - uses: o/q" % A)
        code, _ = self.run_case({"w.yml": base.encode()}, {"w.yml": head.encode()}, vulnerable=("o/r",))
        self.assertEqual(code, aa.FINDINGS)
        self.assertIn(("w.yml", 4, "o/r", True), self.actions)
        # a tag at another commit, added the same way
        mismatched = base.replace("      - uses: o/q", "      - uses: o/r@%s # v1.2.3\r      - uses: o/q" % B)
        code, _ = self.run_case({"w.yml": base.encode()}, {"w.yml": mismatched.encode()}, vulnerable=())
        self.assertEqual(code, aa.FINDINGS)
        self.assertIn(("w.yml", 4, "o/r", True), self.actions)

    def test_a_copy_of_a_vulnerable_pin_on_the_same_line(self) -> None:
        head = ONE.replace("      - uses: o/r", "      - uses: o/r@%s # v1.2.3\r      - uses: o/r" % A)
        code, _ = self.run_case({"w.yml": ONE.encode()}, {"w.yml": head.encode()}, vulnerable=("o/r",))
        self.assertEqual(code, aa.FINDINGS)
        self.assertIn(("w.yml", 4, "o/r", True), self.actions)

    def test_an_added_unpinned_ref_before_a_parse_finding_on_one_line(self) -> None:
        base = "jobs:\n  a:\n    steps:\n      - uses: o/q@%s\n" % A  # no version comment: a finding
        head = base.replace("      - uses: o/q", "      - uses: o/r@v1 # v1\r      - uses: o/q")
        code, _ = self.run_case({"w.yml": base.encode()}, {"w.yml": head.encode()}, vulnerable=())
        self.assertEqual(code, aa.FINDINGS)
        self.assertIn(("w.yml", 4, "o/r", True), self.actions)
        self.assertIn(("w.yml", 4, "o/q", False), self.actions)

    def test_a_line_break_finding_fails_a_pull_request_that_adds_it_and_warns_when_it_was_there(self) -> None:
        clean = ONE + "      - run: echo a\n"
        broken = ONE + "      - run: echo a\N{LINE SEPARATOR}b\n"
        self.assertEqual(self.run_case({"w.yml": clean.encode()}, {"w.yml": broken.encode()}, vulnerable=()),
                         (aa.FINDINGS, [("w.yml", 5, True)]))
        self.assertIn(("w.yml", 5, "(line", True), self.actions)
        # already in the base: only a warning, also when an unrelated line is added above it
        moved = broken.replace("    steps:\n", "    env:\n      X: 1\n    steps:\n")
        self.assertEqual(self.run_case({"w.yml": broken.encode()}, {"w.yml": moved.encode()}, vulnerable=()),
                         (aa.UNTOUCHED_ONLY, [("w.yml", 7, False)]))
        # a changed line keeps no identity: touched
        changed = broken.replace("echo a", "echo c")
        self.assertEqual(self.run_case({"w.yml": broken.encode()}, {"w.yml": changed.encode()}, vulnerable=())[0], aa.FINDINGS)
        # CRLF stays allowed
        self.assertEqual(self.run_case({"w.yml": clean.encode()}, {"w.yml": clean.replace("\n", "\r\n").encode()}, vulnerable=()),
                         (aa.CLEAN, []))

    def test_symbolic_links_are_findings_in_both_modes(self) -> None:
        root = Path(tempfile.mkdtemp())
        try:
            (root / ".github/workflows").mkdir(parents=True)
            (root / "elsewhere/x").mkdir(parents=True)
            (root / "elsewhere/w.yml").write_text(ONE, encoding="utf-8")
            (root / "elsewhere/x/action.yml").write_text("runs:\n  steps:\n    - uses: o/r@%s # v1.2.3\n" % A, encoding="utf-8")
            (root / ".github/workflows/real.yml").write_text("on: push\n", encoding="utf-8")
            git(root, "init", "-q")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "base")
            rev = git(root, "rev-parse", "HEAD")
            (root / ".github/workflows/l.yml").symlink_to("../../elsewhere/w.yml")
            (root / ".github/actions").mkdir()
            (root / ".github/actions/x").symlink_to("../../elsewhere/x")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "links")
            expected = [".github/actions/x", ".github/workflows/l.yml"]
            # the work tree (the daily run) and git's tree (a pull request) name the same links, read nothing behind them
            work_pins, work = aa.read_pins(root)
            self.assertEqual(sorted(f.pin.file for f in work if f.pin.action == aa.SYMLINK), expected)
            self.assertEqual(work_pins, [])
            tree = aa.git_tree(root, "HEAD")
            self.assertEqual(sorted(p for p, t in tree.items() if t is None), expected)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = aa.main(["--changed-from", rev], fetch=FakeApi({}), root=root)
            self.assertEqual(code, aa.FINDINGS, out.getvalue())
            self.assertIn("::error file=.github/workflows/l.yml,line=1::(symbolic link)", out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = aa.main(["--changed-from", "HEAD"], fetch=FakeApi({}), root=root)
            self.assertEqual(code, aa.UNTOUCHED_ONLY, out.getvalue())  # already there: a warning
        finally:
            shutil.rmtree(root)

    def test_crlf(self) -> None:
        crlf = ONE.replace("\n", "\r\n")
        self.assertEqual(self.run_case({"w.yml": crlf.encode()}, {"w.yml": crlf.replace(A, B).encode()}),
                         (aa.FINDINGS, [("w.yml", 4, True)]))
        # unchanged CRLF lines stay untouched, and the tag carries no CR
        self.assertEqual(self.run_case({"w.yml": crlf.encode()}, {"w.yml": crlf.encode(), "x.yml": b"x: 1\n"}),
                         (aa.UNTOUCHED_ONLY, [("w.yml", 4, False)]))


class Robustness(unittest.TestCase):
    def test_a_non_ascii_action_is_a_finding_and_prints_under_strict_utf8(self) -> None:
        root = tree({})
        try:
            raw = b"jobs:\n  a:\n    steps:\n      - uses: o/r/\xff\xc3\xa4@" + A.encode() + b" # v1.2.3\n"
            (root / ".github/workflows/w.yml").write_bytes(raw)
            pins, findings = aa.read_pins(root)
            self.assertEqual(pins, [])
            self.assertEqual([f.kind for f in findings], ["not an owner/repo@ref reference"])
            buffer = io.BytesIO()
            strict = io.TextIOWrapper(buffer, encoding="utf-8", errors="strict")
            report = root / "r.md"
            with contextlib.redirect_stdout(strict):
                code = aa.main(["--report", str(report)], fetch=FakeApi({}), root=root)
            strict.flush()
            self.assertEqual(code, aa.FINDINGS)
            self.assertIn(b"::error file=.github/workflows/w.yml,line=4::o/r/??@", buffer.getvalue())
            report.read_text(encoding="ascii")  # every outside value cleaned
        finally:
            shutil.rmtree(root)

    def test_no_exception_but_check_error_leaves_main(self) -> None:
        root = tree({"w.yml": ONE})
        try:
            def broken(url: str) -> tuple[Any, str | None]:
                raise KeyError("something unexpected")

            report = root / "r.md"
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = aa.main(["--report", str(report)], fetch=broken, root=root)
            # fails closed: exit 1, never 2, which a pull request would only warn on
            self.assertEqual(code, aa.FINDINGS)
            self.assertIn("unexpected error", report.read_text(encoding="utf-8"))
            self.assertIn("::error::the advisory check failed: KeyError", out.getvalue())
        finally:
            shutil.rmtree(root)

    def test_a_short_cat_file_answer_is_could_not_run(self) -> None:
        listing = b"100644 blob %s\t.github/workflows/w.yml\0" % A.encode()
        for data in (b"%s blob 10\nabc" % A.encode(), b"%s blob 3\nabcX" % A.encode(), b"%s blob 3\nabc" % A.encode()):
            with self.subTest(data=data), mock.patch.object(aa, "git", side_effect=[listing, data]):
                with self.assertRaises(aa.CheckError):
                    aa.git_tree(Path("."), "HEAD")
        with mock.patch.object(aa, "git", side_effect=[listing, b"%s blob 3\nabc\n" % A.encode()]):
            self.assertEqual(aa.git_tree(Path("."), "HEAD"), {".github/workflows/w.yml": "abc"})

    def test_wanted_takes_no_trailing_newline(self) -> None:
        self.assertIsNone(aa.WANTED.match(".github/workflows/w.yml\n"))
        self.assertIsNotNone(aa.WANTED.match(".github/workflows/w.yml"))


if __name__ == "__main__":
    unittest.main()
