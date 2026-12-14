#!/usr/bin/env python3
"""Every outside action this repository pins by commit SHA, checked against the GitHub Advisory Database.

GitHub raises no advisory alert for an action pinned by SHA, only for one referenced by a version
(context/process.md, the entry on Dependabot). This check closes that gap for the pins:

1. It reads every `uses: owner/repo[/path]@<sha> # <tag>` in `.github/workflows/*.yml` and
   `.github/actions/*/action.yml`. Local actions (`./...`) and `docker://` images are skipped.
   A pin that is not 40 hex digits, or that has no tag in its comment, is a finding.
2. The comment's tag must point at the pinned commit: `git/matching-refs/tags/<tag>`, the exact ref,
   an annotated tag peeled through `git/tags/<sha>` down to its commit. Otherwise "pin and comment
   disagree".
3. The advisories of ecosystem `actions` for the package `owner/repo`: those GitHub says affect
   `owner/repo@<version>` (`affects=`), and, checked here, every advisory of the package whose
   `vulnerable_version_range` holds the version (a small comparator: `<`, `<=`, `>`, `>=`, `=`,
   comma-joined; pre-releases by semver precedence). The two are joined; an unreadable range counts
   as affecting. The version is the tag without its leading `v` (`v2.0.0-rc.1` gives 2.0.0-rc.1);
   only a tag that does not start with a version is read after its last `-v` (`lint-v0.20.3.1`
   gives 0.20.3.1). An action in a subdirectory is asked for as `owner/repo` and by its full name.
   Redirects are followed only within the API, so the token never leaves it.

Any HTTP error, rate limit, network error or answer of the wrong shape is "the check could not run",
never a clean result.

    python3 tools/action_advisories.py [--changed-from REV] [--report FILE]

`--changed-from REV` (a pull request; ci passes the merge commit's first parent, HEAD^1) sorts the
findings into pins on lines the diff REV..HEAD adds or changes ("touched") and all others.

Exit codes:
    0  clean
    1  findings: with --changed-from, on a touched pin (the pull request fails); without it, any
    2  the check could not run (and no finding of status 1)
    3  with --changed-from only: findings on untouched pins alone (a warning)

GH_TOKEN or GITHUB_TOKEN is sent when set (without one GitHub allows 60 calls an hour). The report
(`--report`) is markdown for the issue body; every value from outside is in a code span, so nothing
in it mentions anyone. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.github.com"
API_VERSION = "2022-11-28"

CLEAN, FINDINGS, COULD_NOT_RUN, UNTOUCHED_ONLY = 0, 1, 2, 3
REPORT_LIMIT = 60000  # characters: the issue text adds a line, GitHub's limit is 65536

# `uses:` as a step's first key (`- uses:`) or a later one; the value plain or quoted; a comment after it.
# A `#` starts a comment only after whitespace, as in YAML; `@sha#v1` stays one value (and so no SHA).
USES = re.compile(r"""^\s*(?:-\s+)?uses:\s*(["']?)([^\s"']+)\1(?:\s+#\s*(.*?))?\s*$""")
ACTION = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)((?:/[^@\s]+)?)@(\S+)$")
SHA = re.compile(r"^[0-9a-f]{40}$")
ANY_SHA = re.compile(r"^[0-9a-fA-F]{40}$")
TAG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+/-]*$")
# A tag's version: `v1.2.3`, `1.2`, `v2.0.0-rc.1`; only a tag that does not start with one is read
# after its last `-v` (`lint-v0.20.3.1`).
VERSION_TAG = re.compile(r"^v?(\d+(?:\.\d+)*(?:-[0-9A-Za-z.-]+)?)$")
SUFFIX_VERSION_TAG = re.compile(r"^.*-v(\d+(?:\.\d+)*(?:-[0-9A-Za-z.-]+)?)$")
VERSION = re.compile(r"^(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?$")
CONSTRAINT = re.compile(r"^(<=|>=|<|>|=)?\s*v?(\S+)$")
GHSA = re.compile(r"^GHSA(?:-[23456789cfghjmpqrvwx]{4}){3}$")
SEVERITIES = {"low", "medium", "moderate", "high", "critical", "unknown"}
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")

# fetch(url) -> (decoded JSON, URL of the next page or None); raises CheckError.
Fetch = Callable[[str], "tuple[Any, str | None]"]


class CheckError(Exception):
    """The check could not run: a network, HTTP or answer problem."""


@dataclass(frozen=True)
class Pin:
    file: str  # relative to the root
    line: int
    action: str  # owner/repo[/path]
    repo: str  # owner/repo: the advisory package name
    ref: str
    tag: str | None


@dataclass
class Finding:
    pin: Pin
    kind: str
    detail: str
    touched: bool = True


@dataclass
class Result:
    pins: list[Pin]
    findings: list[Finding] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    classified: bool = False  # --changed-from given

    def exit_code(self) -> int:
        if any(f.touched for f in self.findings):
            return FINDINGS
        if self.errors:
            return COULD_NOT_RUN
        return UNTOUCHED_ONLY if self.findings else CLEAN


# --- the pins ----------------------------------------------------------------------------------


def files(root: Path) -> list[Path]:
    found = set()
    for pattern in (".github/workflows/*.yml", ".github/workflows/*.yaml", ".github/actions/*/action.yml", ".github/actions/*/action.yaml"):
        found |= set(root.glob(pattern))
    return sorted(found)


def parse_pins(name: str, text: str) -> tuple[list[Pin], list[Finding]]:
    """The outside pins of one file, and the findings their form alone gives."""
    pins: list[Pin] = []
    findings: list[Finding] = []
    for number, line in enumerate(text.splitlines(), 1):
        match = USES.match(line)
        if not match:
            continue
        value, comment = match.group(2), match.group(3) or ""
        if value.startswith("./") or value.startswith("docker://"):
            continue
        action = ACTION.match(value)
        if not action:
            # an outside reference this reader cannot place is never skipped silently
            pin = Pin(name, number, value, value, "", None)
            findings.append(Finding(pin, "not an owner/repo@ref reference", "`uses: %s`" % clean(value)))
            continue
        owner, repo, path, ref = action.groups()
        if {owner, repo} & {".", ".."}:
            pin = Pin(name, number, value, value, "", None)
            findings.append(Finding(pin, "not an owner/repo@ref reference", "`uses: %s`" % clean(value)))
            continue
        word = comment.split()[0] if comment.split() else ""
        tag = word if is_tag(word) else None
        pin = Pin(name, number, "%s/%s%s" % (owner, repo, path), "%s/%s" % (owner, repo), ref, tag)
        pins.append(pin)
        if not SHA.match(ref):
            findings.append(Finding(pin, "not pinned by commit SHA", "ref `%s`" % clean(ref)))
        elif tag is None:
            findings.append(Finding(pin, "no version comment", "no `# <tag>` after the SHA"))
    return pins, findings


def is_tag(word: str) -> bool:
    """A tag name that goes into an API path as it is: no `.` or `..` segment, none empty."""
    return bool(TAG.match(word)) and not any(part in ("", ".", "..") for part in word.split("/"))


def read_pins(root: Path) -> tuple[list[Pin], list[Finding]]:
    pins: list[Pin] = []
    findings: list[Finding] = []
    for path in files(root):
        found, problems = parse_pins(path.relative_to(root).as_posix(), path.read_text(encoding="utf-8"))
        pins += found
        findings += problems
    return pins, findings


# --- the diff ----------------------------------------------------------------------------------


def changed_lines(diff: str) -> set[tuple[str, int]]:
    """(file, line) of every line a `git diff --unified=0` adds or changes, on the new side.

    A file's header runs from its `diff --git` line to its first `@@`; only there is `+++ ` the
    file name. In a hunk, an added line whose text starts with `++ ` reads `+++ ` too."""
    changed: set[tuple[str, int]] = set()
    current: str | None = None
    in_header = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_header, current = True, None
        elif in_header and line.startswith("+++ "):
            current = diff_path(line[4:])  # None for /dev/null: a deleted file
        elif line.startswith("@@"):  # a hunk body line starts with +, -, space or backslash, never @
            in_header = False
            match = HUNK.match(line)
            if not match:
                raise CheckError("an unreadable hunk header in the diff: %r" % line[:80])
            if current is not None:
                start, count = int(match.group(1)), int(match.group(2) if match.group(2) is not None else 1)
                changed |= {(current, n) for n in range(start, start + count)}
    return changed


def diff_path(target: str) -> str | None:
    """The path of a `+++ ` line: `b/<path>`, or git's C-quoted `"b/<path>"`; None for /dev/null.

    git ends the line with a tab when an unquoted name holds a space."""
    if target.endswith("\t") and not target.startswith('"'):
        target = target[:-1]
    if target.startswith('"') and target.endswith('"') and len(target) >= 2:
        raw, out, i = target[1:-1], bytearray(), 0
        escapes = {"n": 10, "t": 9, '"': 34, "\\": 92, "a": 7, "b": 8, "f": 12, "r": 13, "v": 11}
        while i < len(raw):
            if raw[i] == "\\" and re.match(r"[0-7]{3}", raw[i + 1 : i + 4]):
                out.append(int(raw[i + 1 : i + 4], 8))
                i += 4
            elif raw[i] == "\\" and raw[i + 1 : i + 2] in escapes:
                out.append(escapes[raw[i + 1]])
                i += 2
            else:
                out += raw[i].encode("utf-8")
                i += 1
        target = out.decode("utf-8", errors="replace")
    return target[2:] if target.startswith("b/") else None


def git_changed_lines(root: Path, base: str) -> set[tuple[str, int]]:
    # quotepath off: a non-ASCII name comes as it is (diff_path still reads a quoted one)
    args = ["git", "-C", str(root), "-c", "core.quotepath=false", "diff", "--unified=0", "--no-color", "--no-ext-diff",
            "--no-renames", base, "HEAD", "--", ".github"]
    # the repository at root, not one a GIT_DIR or GIT_OBJECT_DIRECTORY of a hook or a harness names
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CheckError("git diff could not run: %s" % error) from error
    if done.returncode != 0:
        raise CheckError("git diff %s HEAD failed: %s" % (base, done.stderr.strip()[:200]))
    return changed_lines(done.stdout)


# --- versions and ranges -----------------------------------------------------------------------


def version_of(tag: str) -> str | None:
    match = VERSION_TAG.match(tag) or SUFFIX_VERSION_TAG.match(tag)
    return match.group(1) if match else None


def parse_version(text: str) -> tuple[tuple[int, ...], str | None]:
    match = VERSION.match(text.strip())
    if not match:
        raise ValueError("not a version: %r" % text)
    return tuple(int(part) for part in match.group(1).split(".")), match.group(2)


def compare(a: str, b: str) -> int:
    """-1, 0 or 1; missing parts are 0 (4 == 4.0.0), a pre-release sorts before its release, and
    pre-releases by semver precedence (rc.2 < rc.10, alpha < alpha.1 < alpha.beta < beta)."""
    (na, pa), (nb, pb) = parse_version(a), parse_version(b)
    width = max(len(na), len(nb))
    na, nb = na + (0,) * (width - len(na)), nb + (0,) * (width - len(nb))
    if na != nb:
        return -1 if na < nb else 1
    if pa == pb:
        return 0
    if pa is None or pb is None:
        return 1 if pa is None else -1
    ka, kb = prerelease_key(pa), prerelease_key(pb)
    return 0 if ka == kb else (-1 if ka < kb else 1)


def prerelease_key(text: str) -> list[tuple[int, int, str]]:
    """Numeric identifiers by value and before alphanumeric ones; a shorter list first on an equal prefix."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in text.split(".")]


def in_range(version: str, spec: str) -> bool:
    """Whether `version` is in a vulnerable_version_range such as `< 4.0.2` or `>= 1.0, < 1.2.3`.

    Raises ValueError on a range or version it cannot read."""
    parts = [part.strip() for part in spec.split(",")]
    if not parts or not all(parts):
        raise ValueError("empty range %r" % spec)
    for part in parts:
        match = CONSTRAINT.match(part)
        if not match:
            raise ValueError("unreadable constraint %r" % part)
        op, bound = match.group(1) or "=", match.group(2)
        c = compare(version, bound)
        held = {"<": c < 0, "<=": c <= 0, ">": c > 0, ">=": c >= 0, "=": c == 0}[op]
        if not held:
            return False
    return True


# --- the API -----------------------------------------------------------------------------------


class ApiOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only within the API. urllib copies the request's headers, the token's
    Authorization among them, to whatever host a redirect names; anywhere else is refused."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if not newurl.startswith(API + "/"):
            raise CheckError("HTTP %d redirect off the API, to %s, refused" % (code, newurl[:120]))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urllib_fetch(token: str | None, timeout: float, opener: urllib.request.OpenerDirector | None = None) -> Fetch:
    opener = opener or urllib.request.build_opener(ApiOnlyRedirect)

    def fetch(url: str) -> tuple[Any, str | None]:
        request = urllib.request.Request(url)
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("X-GitHub-Api-Version", API_VERSION)
        request.add_header("User-Agent", "action-advisories")
        if token:
            request.add_header("Authorization", "Bearer %s" % token)
        try:
            with opener.open(request, timeout=timeout) as response:
                body = response.read()
                link = response.headers.get("Link", "")
        except urllib.error.HTTPError as error:
            hint = " (rate limit)" if error.code in (403, 429) and error.headers.get("X-RateLimit-Remaining") == "0" else ""
            raise CheckError("HTTP %d%s for %s" % (error.code, hint, url)) from error
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise CheckError("no answer for %s: %s" % (url, error)) from error
        try:
            data = json.loads(body)
        except ValueError as error:
            raise CheckError("not JSON from %s" % url) from error
        return data, next_page(link)

    return fetch


def next_page(link: str) -> str | None:
    for part in link.split(","):
        match = re.match(r'\s*<([^>]+)>\s*;\s*rel="next"', part)
        if match:
            url = match.group(1)
            # the token goes to the API only
            return url if url.startswith(API + "/") else None
    return None


def get(fetch: Fetch, url: str) -> Any:
    return fetch(url)[0]


def get_all(fetch: Fetch, url: str, pages: int = 20) -> list[Any]:
    out: list[Any] = []
    next_url: str | None = url
    for _ in range(pages):
        if next_url is None:
            return out
        data, next_url = fetch(next_url)
        if not isinstance(data, list):
            raise CheckError("not a list from %s" % url)
        out += data
    if next_url is not None:
        raise CheckError("more than %d pages from %s" % (pages, url))
    return out


def tag_commit(fetch: Fetch, repo: str, tag: str) -> str | None:
    """The commit the tag points at, an annotated tag peeled; None when the tag does not exist."""
    if not is_tag(tag) or any(part in (".", "..") for part in repo.split("/")):
        raise CheckError("tag %s of %s: not a name to put in an API path" % (tag, repo))
    refs = get(fetch, "%s/repos/%s/git/matching-refs/tags/%s" % (API, repo, urllib.parse.quote(tag, safe="/")))
    if not isinstance(refs, list):
        raise CheckError("matching-refs of %s is not a list" % repo)
    exact = [r for r in refs if isinstance(r, dict) and r.get("ref") == "refs/tags/%s" % tag]
    if not exact:
        return None
    obj = exact[0].get("object")
    for _ in range(5):
        if not isinstance(obj, dict) or not isinstance(obj.get("sha"), str) or not ANY_SHA.match(obj["sha"]):
            raise CheckError("tag %s of %s: no object with a SHA in the answer" % (tag, repo))
        kind, sha = obj.get("type"), obj["sha"].lower()
        if kind == "commit":
            return sha
        if kind in ("tree", "blob"):
            return "%s %s" % (kind, sha)  # a tag of a tree or blob: never the pin
        if kind != "tag":
            raise CheckError("tag %s of %s: an object of type %r" % (tag, repo, kind))
        peeled = get(fetch, "%s/repos/%s/git/tags/%s" % (API, repo, sha))
        obj = peeled.get("object") if isinstance(peeled, dict) else None
    raise CheckError("tag %s of %s: more than five tags deep" % (tag, repo))


def advisories_url(repo: str, version: str | None) -> str:
    affects = repo if version is None else "%s@%s" % (repo, version)
    return "%s/advisories?ecosystem=actions&affects=%s&per_page=100" % (API, urllib.parse.quote(affects, safe="/@"))


def advisories(fetch: Fetch, url: str) -> list[dict[str, Any]]:
    """The advisories of one listing, withdrawn ones left out; an entry that is no object is an error."""
    out = []
    for advisory in get_all(fetch, url):
        if not isinstance(advisory, dict):
            raise CheckError("an advisory that is no object from %s" % url)
        if not advisory.get("withdrawn_at"):
            out.append(advisory)
    return out


def entries(advisory: Any, repo: str, action: str) -> list[dict[str, Any]]:
    """The advisory's vulnerability entries for this action's package (ecosystem actions)."""
    if not isinstance(advisory, dict) or not isinstance(advisory.get("vulnerabilities"), list):
        raise CheckError("an advisory of %s without vulnerabilities" % repo)
    names = {repo.lower(), action.lower()}
    out = []
    for entry in advisory["vulnerabilities"]:
        package = entry.get("package") if isinstance(entry, dict) else None
        if isinstance(package, dict) and package.get("ecosystem") == "actions" and str(package.get("name", "")).lower() in names:
            out.append(entry)
    return out


def advisory_findings(fetch: Fetch, repo: str, action: str, version: str) -> list[str]:
    """One detail line per advisory affecting the version: by `affects`, by the range here, or both."""
    hits: dict[str, tuple[dict[str, Any], list[dict[str, Any]], set[str]]] = {}
    # the package is owner/repo; an action in a subdirectory is asked for by its full name too
    names = [repo] if action.lower() == repo.lower() else [repo, action]
    for name in names:
        for advisory in advisories(fetch, advisories_url(name, version)):
            hits.setdefault(str(advisory.get("ghsa_id")), (advisory, entries(advisory, repo, action), set()))[2].add("affects")
    for advisory in [a for name in names for a in advisories(fetch, advisories_url(name, None))]:
        for entry in entries(advisory, repo, action):
            spec = str(entry.get("vulnerable_version_range") or "")
            try:
                affected = in_range(version, spec)
            except ValueError:
                affected = True  # a range this cannot read counts as affecting, never as clean
            if affected:
                hits.setdefault(str(advisory.get("ghsa_id")), (advisory, entries(advisory, repo, action), set()))[2].add("range")
    return [describe(advisory, found, how) for _, (advisory, found, how) in sorted(hits.items())]


def describe(advisory: dict[str, Any], found: list[dict[str, Any]], how: set[str]) -> str:
    ghsa = str(advisory.get("ghsa_id"))
    ghsa = ghsa if GHSA.match(ghsa) else "an advisory with an unreadable id"
    severity = str(advisory.get("severity") or "unknown")
    severity = severity if severity in SEVERITIES else "unknown"
    ranges = ", ".join(sorted({safe_range(e.get("vulnerable_version_range")) for e in found})) or "`?`"
    patched = ", ".join(sorted({safe_version(first_patched(e)) for e in found})) or "`none`"
    link = " (https://github.com/advisories/%s)" % ghsa if GHSA.match(ghsa) else ""
    return "`%s`%s, severity %s, affected %s, first patched %s, found by %s" % (
        ghsa, link, severity, ranges, patched, " and ".join(sorted(how)))


def first_patched(entry: dict[str, Any]) -> Any:
    value = entry.get("first_patched_version")
    return value.get("identifier") if isinstance(value, dict) else value


def safe_range(value: Any) -> str:
    text = str(value or "")
    return "`%s`" % text if re.fullmatch(r"[0-9A-Za-z.,<>= -]{1,80}", text) else "`(unreadable range)`"


def safe_version(value: Any) -> str:
    if value is None:
        return "`none`"
    text = str(value)
    return "`%s`" % text if re.fullmatch(r"[0-9A-Za-z.+-]{1,40}", text) else "`(unreadable)`"


def clean(value: str, limit: int = 120) -> str:
    """Printable ASCII without backticks, short: for a code span."""
    return re.sub(r"[^\x20-\x7e]|`", "?", value)[:limit]


# --- the check ---------------------------------------------------------------------------------


def check(root: Path, fetch: Fetch, changed: set[tuple[str, int]] | None) -> Result:
    pins, findings = read_pins(root)
    result = Result(pins=pins, findings=findings, classified=changed is not None)
    seen: dict[tuple[str, str, str, str], tuple[list[tuple[str, str]], str | None]] = {}
    for pin in pins:
        if not SHA.match(pin.ref) or pin.tag is None:
            continue
        key = (pin.action, pin.repo, pin.ref, pin.tag)
        if key not in seen:
            seen[key] = check_one(fetch, pin)
        problems, error = seen[key]
        result.findings += [Finding(pin, kind, detail) for kind, detail in problems]
        if error and error not in result.errors:
            result.errors.append(error)
    if changed is not None:
        for finding in result.findings:
            finding.touched = (finding.pin.file, finding.pin.line) in changed
    result.findings.sort(key=lambda f: (f.pin.file, f.pin.line, f.kind, f.detail))
    return result


def check_one(fetch: Fetch, pin: Pin) -> tuple[list[tuple[str, str]], str | None]:
    """(kind, detail) findings for one distinct pin, and the error that stopped its check."""
    assert pin.tag is not None
    problems: list[tuple[str, str]] = []
    try:
        commit = tag_commit(fetch, pin.repo, pin.tag)
        if commit is None:
            problems.append(("pin and comment disagree", "tag `%s` does not exist in `%s`" % (clean(pin.tag), clean(pin.repo))))
        elif commit != pin.ref.lower():
            problems.append(("pin and comment disagree", "tag `%s` is `%s`, not the pinned SHA" % (clean(pin.tag), clean(commit))))
        version = version_of(pin.tag)
        if version is None:
            problems.append(("comment is not a version", "tag `%s` names no version to check advisories for" % clean(pin.tag)))
            return problems, None
        for detail in advisory_findings(fetch, pin.repo, pin.action, version):
            problems.append(("advisory", "version `%s`: %s" % (clean(version), detail)))
        return problems, None
    except CheckError as error:
        # plain text: the report puts the whole line in one code span
        return problems, clean("%s@%s (%s): %s" % (pin.action, pin.tag, pin.ref[:12], error), 300)


# --- output ------------------------------------------------------------------------------------


def summary(result: Result) -> str:
    code = result.exit_code()  # unclassified findings stay touched, so daily never gives 3
    return {
        CLEAN: "clean",
        FINDINGS: "findings on pins this change touches" if result.classified else "findings",
        COULD_NOT_RUN: "the check could not run",
        UNTOUCHED_ONLY: "findings on pins this change does not touch only",
    }[code]


def report(result: Result) -> str:
    actions = {(p.action, p.ref) for p in result.pins}
    lines = [
        "## Advisory check of the pinned actions",
        "",
        "**Result:** %s." % summary(result),
        "",
        "Checked %d pins of %d distinct actions in `.github/workflows/` and `.github/actions/`." % (len(result.pins), len(actions)),
    ]
    if result.findings:
        lines += ["", "### Findings", ""]
        for f in result.findings:
            where = "" if not result.classified else (" (touched)" if f.touched else " (not touched by this change)")
            ref = "@`%s`" % clean(f.pin.ref) if f.pin.ref else ""
            tag = " `# %s`" % clean(f.pin.tag) if f.pin.tag else ""
            lines.append("- `%s:%d` `%s`%s%s%s: %s: %s" % (clean(f.pin.file), f.pin.line, clean(f.pin.action), ref, tag, where, f.kind, f.detail))
    if result.errors:
        lines += ["", "### The check could not run", "", "Not checked, so not known to be clean:", ""]
        lines += ["- `%s`" % clean(e, 300) for e in result.errors]
    return "\n".join(lines) + "\n"


def capped(text: str) -> str:
    """The report for the issue: an issue body or comment holds 65536 characters."""
    if len(text) <= REPORT_LIMIT:
        return text
    cut = text.rfind("\n", 0, REPORT_LIMIT) + 1
    return text[:cut] + "\n(The report is cut at %d characters; the run's log has all of it.)\n" % REPORT_LIMIT


def escape_data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(text: str) -> str:
    return escape_data(text).replace(":", "%3A").replace(",", "%2C")


def annotations(result: Result) -> Iterable[str]:
    for f in result.findings:
        level = "error" if f.touched or not result.classified else "warning"
        yield "::%s file=%s,line=%d::%s" % (level, escape_property(f.pin.file), f.pin.line, escape_data("%s %s: %s" % (f.pin.action, f.kind, f.detail)))
    for error in result.errors:
        yield "::warning::%s" % escape_data("advisory check could not run: %s" % error)


def main(argv: list[str] | None = None, fetch: Fetch | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--changed-from", metavar="REV", help="classify findings by the lines REV..HEAD adds or changes")
    parser.add_argument("--report", type=Path, help="write the markdown report here")
    parser.add_argument("--timeout", type=float, default=20.0, help="seconds per request (default 20)")
    args = parser.parse_args(argv)
    if fetch is None:
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            print("no GH_TOKEN or GITHUB_TOKEN: unauthenticated, 60 requests an hour", file=sys.stderr)
        fetch = urllib_fetch(token, args.timeout)
    changed: set[tuple[str, int]] | None = None
    early_error = None
    if args.changed_from:
        try:
            changed = git_changed_lines(root, args.changed_from)
        except CheckError as error:
            early_error = str(error)
    if early_error is not None:
        # without the diff no finding can be sorted: nothing is called clean
        result = Result(pins=read_pins(root)[0], errors=[clean(early_error, 300)], classified=True)
    else:
        result = check(root, fetch, changed)
    text = report(result)
    print(text)
    for line in annotations(result):
        print(line)
    if args.report:
        args.report.write_text(capped(text), encoding="utf-8")
    return result.exit_code()


if __name__ == "__main__":
    sys.exit(main())
