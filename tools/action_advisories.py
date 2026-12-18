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

`--changed-from REV` (a pull request; ci passes the merge commit's first parent, HEAD^1) reads the
files from git's trees of HEAD and REV, not the work tree and no diff, and sorts the findings: a pin
is "touched" when HEAD holds more pins of its identity (file, action, ref, comment tag) than REV
does. A moved line is untouched; a second copy of a line, a renamed file and a new file are touched.

Every file is read as bytes, decoded as UTF-8 (surrogateescape, as Python names files) and split
on LF only, one CR before it dropped: line numbers are git's. A line holding another break (a lone
CR, U+0085, U+2028, U+2029) is a finding, and so is a symbolic link at `.github`, its `workflows`
or `actions`, an action's directory or a wanted file: neither is read the same way by every reader.

Exit codes:
    0  clean
    1  findings: with --changed-from, on a touched pin (the pull request fails); without it, any
    2  the check could not run (and no finding of status 1)
    3  with --changed-from only: findings on untouched pins alone (a warning)
An unexpected error (anything but "could not run") is exit 1 with a report saying so: 2 would only
warn on a pull request, so input that crashed the check would pass.

GH_TOKEN or GITHUB_TOKEN is sent when set (without one GitHub allows 60 calls an hour). The report
(`--report`) is markdown for the issue body; every value from outside is in a code span, so nothing
in it mentions anyone. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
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
# the subpath printable non-space ASCII without `@`: a name that becomes part of an API query
ACTION = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)((?:/[!-?A-~]+)?)@(\S+)\Z")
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
# The files read, by their path from the repository root: the work tree's and git's trees alike.
WANTED = re.compile(r"^\.github/(?:workflows/[^/]+\.ya?ml|actions/[^/]+/action\.ya?ml)\Z")
# Where a symbolic link would put files out of reach of a reader that does not follow it (git's tree).
LINKED = re.compile(r"^\.github(?:/workflows|/actions(?:/[^/]+)?)?\Z")

# fetch(url) -> (decoded JSON, URL of the next page or None); raises CheckError.
Fetch = Callable[[str], "tuple[Any, str | None]"]


class CheckError(Exception):
    """The check could not run: a network, HTTP or answer problem."""


@dataclass(frozen=True)
class Pin:
    file: str  # relative to the root
    line: int
    action: str  # owner/repo[/path]; LINE_BREAK or SYMLINK for a finding on the file's form
    repo: str  # owner/repo: the advisory package name; "" for LINE_BREAK and SYMLINK
    ref: str
    tag: str | None
    # the `uses:` segment's index within its LF line (OTHER_BREAKS splits one); -1 for LINE_BREAK and SYMLINK
    segment: int = 0


# Findings on a file's form rather than a reference; their pins never reach the API.
LINE_BREAK = "(line break)"
SYMLINK = "(symbolic link)"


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
    """The work tree's wanted files, none reached through a symbolic link (links() names those)."""
    found = {*root.glob(".github/workflows/*"), *root.glob(".github/actions/*/*")}
    return sorted(p for p in found if p.is_file() and WANTED.match(p.relative_to(root).as_posix()) and not via_link(root, p))


def via_link(root: Path, path: Path) -> bool:
    """Whether the path or a directory between it and the root is a symbolic link."""
    while path != root and root in path.parents:
        if path.is_symlink():
            return True
        path = path.parent
    return False


def links(root: Path) -> list[str]:
    """The work tree's symbolic links where git's tree would hold them as links: `.github`, its
    `workflows` and `actions`, an action's directory, or a wanted file. Nothing below a link is read."""
    found: list[str] = []

    def visit(rel: str) -> bool:  # whether to look inside
        path = root / rel
        if path.is_symlink():
            if LINKED.match(rel) or WANTED.match(rel):
                found.append(rel)
            return False
        return path.is_dir()

    if visit(".github"):
        for sub in ("workflows", "actions"):
            if visit(".github/" + sub):
                for child in sorted((root / ".github" / sub).iterdir()):
                    rel = ".github/%s/%s" % (sub, child.name)
                    if visit(rel) and sub == "actions":
                        for leaf in sorted(child.iterdir()):
                            visit("%s/%s" % (rel, leaf.name))
    return found


def lf_lines(text: str) -> list[str]:
    """The lines of a text as git counts them: split on LF only, one CR before it dropped (CRLF).

    str.splitlines and universal newlines also split on a lone CR, VT, FF, U+001C-U+001E, U+0085,
    U+2028 and U+2029, which would put the line numbers past git's."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


# What a YAML reader may also take for a line break inside one of git's lines: a lone CR (YAML 1.2),
# and U+0085, U+2028, U+2029 (YAML 1.1). A `uses:` after one is still found, at git's line.
OTHER_BREAKS = re.compile("[\r\x85\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}]")


def parse_pins(name: str, text: str) -> tuple[list[Pin], list[Finding]]:
    """The outside pins of one file, and the findings their form alone gives, by git's line numbers.

    A line holding a break other than LF (a lone CR, U+0085, U+2028, U+2029) is a finding of its own,
    once per line: a YAML reader may see a line there that git does not. Its identity carries a hash
    of the line's text, so a pull request that adds or changes such a line touches it, one that
    moves it does not. The `uses:` in each part of such a line are still read, each with its index."""
    pins: list[Pin] = []
    findings: list[Finding] = []
    for number, text_line in enumerate(lf_lines(text), 1):
        breaks = OTHER_BREAKS.findall(text_line)
        if breaks:
            digest = hashlib.sha256(text_line.encode("utf-8", errors="surrogateescape")).hexdigest()[:16]
            marks = ", ".join(sorted({"U+%04X" % ord(c) for c in breaks}))
            findings.append(Finding(Pin(name, number, LINE_BREAK, "", digest, None, -1), "a line break other than LF",
                                    "%s inside the line: a YAML reader may see more lines here than git counts" % marks))
        for segment, line in enumerate(OTHER_BREAKS.split(text_line)):
            pin_or_finding = parse_segment(name, number, segment, line)
            if isinstance(pin_or_finding, Pin):
                pins.append(pin_or_finding)
                findings += form_findings(pin_or_finding)
            elif pin_or_finding is not None:
                findings.append(pin_or_finding)
    return pins, findings


def parse_segment(name: str, number: int, segment: int, line: str) -> Pin | Finding | None:
    """One `uses:` reference: a Pin, a Finding when it is no owner/repo@ref, None when it is none."""
    match = USES.match(line)
    if not match:
        return None
    value, comment = match.group(2), match.group(3) or ""
    if value.startswith("./") or value.startswith("docker://"):
        return None
    action = ACTION.match(value)
    if not action or {action.group(1), action.group(2)} & {".", ".."}:
        # an outside reference this reader cannot place is never skipped silently
        pin = Pin(name, number, clean(value), "", "", None, segment)
        return Finding(pin, "not an owner/repo@ref reference", "`uses: %s`" % clean(value))
    owner, repo, path, ref = action.groups()
    word = comment.split()[0] if comment.split() else ""
    tag = word if is_tag(word) else None
    return Pin(name, number, "%s/%s%s" % (owner, repo, path), "%s/%s" % (owner, repo), ref, tag, segment)


def form_findings(pin: Pin) -> list[Finding]:
    if not SHA.match(pin.ref):
        return [Finding(pin, "not pinned by commit SHA", "ref `%s`" % clean(pin.ref))]
    if pin.tag is None:
        return [Finding(pin, "no version comment", "no `# <tag>` after the SHA")]
    return []


def is_tag(word: str) -> bool:
    """A tag name that goes into an API path as it is: no `.` or `..` segment, none empty."""
    return bool(TAG.match(word)) and not any(part in ("", ".", "..") for part in word.split("/"))


def decode(data: bytes) -> str:
    """A file's bytes as text: UTF-8, surrogateescape as Python names files, so nothing fails or shifts."""
    return data.decode("utf-8", errors="surrogateescape")


def parse_texts(texts: dict[str, str | None]) -> tuple[list[Pin], list[Finding]]:
    """Every file's pins and findings; a path whose text is None is a symbolic link, a finding."""
    pins: list[Pin] = []
    findings: list[Finding] = []
    for name in sorted(texts):
        text = texts[name]
        if text is None:
            findings.append(Finding(Pin(name, 1, SYMLINK, "", "", None, -1), "a symbolic link",
                                    "not followed: git's tree holds it as a link, so what it names is not checked"))
            continue
        found, problems = parse_pins(name, text)
        pins += found
        findings += problems
    return pins, findings


def read_pins(root: Path) -> tuple[list[Pin], list[Finding]]:
    """The work tree's pins (the run without --changed-from), read as bytes: no newline translation."""
    texts: dict[str, str | None] = {p.relative_to(root).as_posix(): decode(p.read_bytes()) for p in files(root)}
    return parse_texts({**texts, **{link: None for link in links(root)}})


# --- touched: HEAD's tree against the base's ---------------------------------------------------

def identity(pin: Pin) -> tuple[str, str, str, str | None]:
    return (pin.file, pin.action, pin.ref, pin.tag)


def identities(pins: list[Pin], findings: list[Finding]) -> Counter[tuple[str, str, str, str | None]]:
    """Every parsed reference and form finding exactly once, keyed by (file, line, segment): a pin and
    the findings its form gives share one key, two `uses:` on one LF line have two (their segments)."""
    keyed = {(p.file, p.line, p.segment): p for p in pins} | {(f.pin.file, f.pin.line, f.pin.segment): f.pin for f in findings}
    return Counter(identity(p) for p in keyed.values())


def touched_identities(head: dict[str, str | None], base: dict[str, str | None]) -> set[tuple[str, str, str, str | None]]:
    """The identities HEAD holds more often than the base: added, changed, copied or renamed pins."""
    more = identities(*parse_texts(head)) - identities(*parse_texts(base))
    return set(more)


def git(root: Path, args: list[str], stdin: bytes | None = None) -> bytes:
    # the repository at root, not one a GIT_DIR or GIT_OBJECT_DIRECTORY of a hook or a harness names
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        done = subprocess.run(["git", "-C", str(root), *args], input=stdin, capture_output=True, timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CheckError("git %s could not run: %s" % (args[0], error)) from error
    if done.returncode != 0:
        stderr = done.stderr.decode("utf-8", errors="replace").strip()[:200]
        raise CheckError("git %s failed: %s" % (" ".join(args[:6]), stderr))
    return done.stdout


def git_tree(root: Path, rev: str) -> dict[str, str | None]:
    """The wanted files of a commit's tree, path to text, read as bytes from git (NUL-separated names);
    a symbolic link where links() would name one in the work tree maps to None (a finding)."""
    # `.github` as the pathspec: a link at `.github` itself is listed too; -r does not enter a link
    listing = git(root, ["ls-tree", "-r", "-z", "--full-tree", rev, "--", ".github"])
    entries: list[tuple[str, str]] = []
    texts: dict[str, str | None] = {}
    for record in listing.split(b"\0"):
        if not record:
            continue
        meta, tab, raw = record.partition(b"\t")
        fields = meta.split(b" ")
        if not tab or len(fields) != 3:
            raise CheckError("an unreadable git ls-tree entry: %r" % record[:80])
        mode, kind, sha = fields
        path = decode(raw)
        if mode == b"120000":  # a symbolic link: a blob holding its target's name
            if LINKED.match(path) or WANTED.match(path):
                texts[path] = None
        elif kind == b"blob" and WANTED.match(path):
            entries.append((path, sha.decode("ascii")))
    if not entries:
        return texts
    data = git(root, ["cat-file", "--batch"], b"".join(b"%s\n" % sha.encode("ascii") for _, sha in entries))
    at = 0
    for path, sha in entries:
        end = data.find(b"\n", at)
        header = data[at:end].split(b" ") if end >= 0 else []
        if len(header) != 3 or header[0].decode("ascii", "replace") != sha or header[1] != b"blob" or not header[2].isdigit():
            raise CheckError("an unreadable git cat-file answer for %s" % sha)
        size = int(header[2])
        after = end + 1 + size  # git ends every object with its own LF
        if after + 1 > len(data) or data[after : after + 1] != b"\n":
            raise CheckError("a short git cat-file answer for %s" % sha)
        texts[path] = decode(data[end + 1 : after])
        at = after + 1
    return texts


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


def check(root: Path, fetch: Fetch, touched: set[tuple[str, str, str, str | None]] | None,
          texts: dict[str, str | None] | None = None) -> Result:
    """The check of the work tree's pins, or of `texts` (path to text) when given; with `touched`
    (the identities touched_identities gives) each finding is sorted into touched or not."""
    pins, findings = read_pins(root) if texts is None else parse_texts(texts)
    result = Result(pins=pins, findings=findings, classified=touched is not None)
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
    if touched is not None:
        for finding in result.findings:
            finding.touched = identity(finding.pin) in touched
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
            # a finding on the file's form (no package) has no ref to show; LINE_BREAK's ref is a hash
            ref = "@`%s`" % clean(f.pin.ref) if f.pin.ref and f.pin.repo else ""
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
        name = f.pin.file.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="replace")  # printable
        yield "::%s file=%s,line=%d::%s" % (level, escape_property(name), f.pin.line, escape_data("%s %s: %s" % (clean(f.pin.action), f.kind, f.detail)))
    for error in result.errors:
        yield "::warning::%s" % escape_data("advisory check could not run: %s" % error)


def main(argv: list[str] | None = None, fetch: Fetch | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--changed-from", metavar="REV", help="check HEAD's tree; touched: pins HEAD holds more often than REV")
    parser.add_argument("--report", type=Path, help="write the markdown report here")
    parser.add_argument("--timeout", type=float, default=20.0, help="seconds per request (default 20)")
    args = parser.parse_args(argv)
    try:
        return run(args, fetch, root)
    except Exception as error:  # noqa: BLE001 - nothing but CheckError is expected; anything else fails closed
        # Exit 1, not 2: on a pull request 2 only warns, so input that crashed the check would pass the gate.
        text = (
            "## Advisory check of the pinned actions\n\n**Result:** the check failed with an unexpected error, "
            "treated as a finding.\n\n- `%s`\n" % clean("%s: %s" % (type(error).__name__, error), 300)
        )
        if args.report:
            args.report.write_text(text, encoding="utf-8")
        print(text)
        print("::error::%s" % escape_data("the advisory check failed: %s" % clean(type(error).__name__)))
        return FINDINGS


def run(args: argparse.Namespace, fetch: Fetch | None, root: Path) -> int:
    if fetch is None:
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            print("no GH_TOKEN or GITHUB_TOKEN: unauthenticated, 60 requests an hour", file=sys.stderr)
        fetch = urllib_fetch(token, args.timeout)
    touched: set[tuple[str, str, str, str | None]] | None = None
    texts: dict[str, str | None] | None = None
    early_error = None
    if args.changed_from:
        try:
            # both sides from git's trees, so they are read the same way
            texts = git_tree(root, "HEAD")
            touched = touched_identities(texts, git_tree(root, args.changed_from))
        except CheckError as error:
            early_error = str(error)
    if early_error is not None:
        # without both trees no finding can be sorted: nothing is called clean
        result = Result(pins=read_pins(root)[0], errors=[clean(early_error, 300)], classified=True)
    else:
        result = check(root, fetch, touched, texts)
    text = report(result)
    if args.report:  # first: the issue gets the report even if the log cannot print
        args.report.write_text(capped(text), encoding="utf-8")
    print(text)
    for line in annotations(result):
        print(line)
    return result.exit_code()


if __name__ == "__main__":
    sys.exit(main())
