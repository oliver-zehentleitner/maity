#!/usr/bin/env python3
"""The text of a GitHub release for a v* or cli-v* tag. Python 3.11+, standard library only.

    python3 tools/release_notes.py hub <version> [--ref REF] [--part notes|title|flags]
    python3 tools/release_notes.py cli <version> [--ref REF] [--part notes|title|flags]

The files are read from git at the tag (`v<version>` or `cli-v<version>`, or
--ref), so it runs the same in the tag's own checkout and in a checkout of main
that has fetched the tags. One exception: web/whats-new.json is read at HEAD
when the tag's copy lacks the version (or the file), as a later checkout may
hold the lines of an older release.

The hub: when `docs/upgrade/<version>.release.md` exists at the tag, it is the
release's text, printed unchanged; the lead writes it at the release fold
(hub/README.md, Releases). Otherwise the text is made from the sources:

- a title line; the count of pull requests only where the upgrade page names it;
- "What's new": the release's English lines in web/whats-new.json (at the tag,
  else in the checkout, which may have them for an older release);
- "Before you upgrade": the bold points under the upgrade page's "points change
  a running hub" line, where it has one; the counts of migrations, the chart
  version and the newest CLI where the page's opening paragraph names them;
  the link to the upgrade page;
- "Get it": PyPI and the image, which publish-image.yml builds from the same tag;
- the link to the release's section of CHANGELOG.md.

The CLI: the changelog bullets for the CLI or the runner (`cli:`, `runner:`,
`hub, cli:` ...) that are in CHANGELOG.md or changelog.d/ at this tag and were
not at the previous cli-v* tag, then PyPI for `maity` and, where the tag has
it, the runner package, then the link to CHANGELOG.md. A bullet's relative
links are made absolute at the tag.

A part whose source is missing at the tag is left out.

--part title prints the release's title; --part flags prints the options for
`gh release create`: a pre-release (a, b, rc) is marked so and never latest, a
CLI release is never latest, a final hub release is latest only when it is
higher than the hub tag --latest-now names (or there is none). With --backfill no release is latest.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "oliver-zehentleitner/maity"
IMAGE = "ghcr.io/oliver-zehentleitner/maity-hub"

VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?")
SECTION = re.compile(r"## \[(?P<version>[^\]]+)\](?: - (?P<date>\d{4}-\d{2}-\d{2}))?\s*")
POINTS = re.compile(r"(?P<intro>\S+ points? change a running hub[^.:]*)[.:]")
BOLD = re.compile(r"- \*\*(?P<text>.+?)\*\*")
PULLS = re.compile(r"merged since (?P<since>\S+): (?P<count>\d+) pull requests")
MIGRATIONS = re.compile(r"\b(?:has (?P<count>\d+|one) migrations?\b|(?P<none>No migration)\b)")
CHART = re.compile(r"The chart goes to (?P<chart>\d+\.\d+\.\d+)")
# A link target that is neither a URL with a scheme, a path from the host's root
# (`/`, `//`) nor an anchor of the page itself.
RELATIVE_LINK = re.compile(r"\]\((?![a-zA-Z][a-zA-Z0-9+.-]*:|#|/)([^)\s]+)\)")
# An inline code span: a run of backticks, its text, the same run again.
CODE_SPAN = re.compile(r"(`+)(?:(?!\1).)+?\1")
NEWEST_CLI = re.compile(r"names CLI (?P<cli>\d+\.\d+\.\d+\S*?) as the newest")


class Git:
    """Files and tags as git has them in a repository."""

    def __init__(self, root: Path = ROOT):
        self.root = root

    def _run(self, *args: str) -> str | None:
        done = subprocess.run(
            ["git", *args], cwd=self.root, capture_output=True, text=True, encoding="utf-8"
        )
        return done.stdout if done.returncode == 0 else None

    def read(self, ref: str, path: str) -> str | None:
        return self._run("show", f"{ref}:{path}")

    def names(self, ref: str, folder: str) -> list[str]:
        """The file names in a folder at ref; `git show` of a tree lists them after a blank line."""
        text = self._run("show", f"{ref}:{folder}/")
        if text is None:
            return []
        listing = text.split("\n\n", 1)[1] if "\n\n" in text else ""
        return [name for name in listing.splitlines() if name and not name.endswith("/")]

    def tags(self, prefix: str) -> list[str]:
        text = self._run("tag", "--list", f"{prefix}*")
        return text.split() if text else []


def version_key(version: str) -> tuple[int, ...] | None:
    """A sort key for 0.1.0a4 < 0.1.0 < 0.1.1; None for anything else."""
    found = VERSION.fullmatch(version)
    if found is None:
        return None
    major, minor, patch, kind, number = found.groups()
    pre = (("a", "b", "rc").index(kind), int(number)) if kind else (3, 0)
    return (int(major), int(minor), int(patch), *pre)


def is_prerelease(version: str) -> bool:
    found = VERSION.fullmatch(version)
    return bool(found and found.group(4))


def tag_of(kind: str, version: str) -> str:
    return f"v{version}" if kind == "hub" else f"cli-v{version}"


def previous_tag(source, kind: str, version: str) -> str | None:
    """The newest tag of the same kind before this version."""
    prefix = tag_of(kind, "")
    key = version_key(version)
    older = []
    for tag in source.tags(prefix):
        tag_key = version_key(tag[len(prefix) :])
        if tag_key is not None and key is not None and tag_key < key:
            older.append((tag_key, tag))
    return max(older)[1] if older else None


def github_anchor(heading: str) -> str:
    """The id GitHub gives a Markdown heading: lower case, punctuation dropped, spaces to hyphens."""
    kept = "".join(c for c in heading.lower() if c.isalnum() or c in " -_")
    return kept.replace(" ", "-")


def changelog_section(text: str | None, version: str) -> tuple[str, str | None] | None:
    """The heading text of the version's section and its date, or None."""
    for line in (text or "").splitlines():
        found = SECTION.fullmatch(line)
        if found and found.group("version") == version:
            return line[3:].strip(), found.group("date")
    return None


def bullets(text: str | None) -> list[str]:
    """Every top-level `- ` bullet with its indented continuation lines, joined to one line."""
    out: list[list[str]] = []
    current: list[str] | None = None
    for line in (text or "").splitlines():
        if line.startswith("- "):
            current = [line[2:].strip()]
            out.append(current)
        elif current is not None and line[:1] in (" ", "\t") and line.strip():
            current.append(line.strip())
        else:
            current = None
    return [" ".join(" ".join(parts).split()) for parts in out]


def is_cli(bullet: str) -> bool:
    """True when the bullet's label (the words before its first colon) names the CLI or the runner."""
    label, colon, _ = bullet.partition(":")
    if not colon or len(label) > 40:
        return False
    words = set(re.split(r"[\s,/]+", label.lower()))
    return bool(words & {"cli", "runner"})


def cli_bullets(source, ref: str) -> list[str]:
    """The CLI and runner bullets of CHANGELOG.md and changelog.d/ at ref, in that order."""
    found = bullets(source.read(ref, "CHANGELOG.md"))
    for name in sorted(source.names(ref, "changelog.d")):
        if name.endswith(".md") and name != "README.md":
            found += bullets(source.read(ref, f"changelog.d/{name}"))
    return [b for b in found if is_cli(b)]


def opening(page: str) -> str:
    """The upgrade page's text before its first `## ` heading, without the title, on one line."""
    lines = []
    for line in page.splitlines():
        if line.startswith("## "):
            break
        if not line.startswith("# "):
            lines.append(line)
    return " ".join(" ".join(lines).split())


def running_hub_points(page: str) -> tuple[str, list[str]] | None:
    """The "N points change a running hub" line and the bold lead of each list item after it."""
    lines = page.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("## "):
            return None
        found = POINTS.match(line)
        if not found:
            continue
        points = []
        for item in lines[index + 1 :]:
            if item.startswith("- "):
                bold = BOLD.match(item)
                if bold is None:
                    return None
                points.append(bold.group("text").rstrip(".:"))
            elif item.strip() and not item.startswith((" ", "\t")):
                break
        return (found.group("intro") + ":", points) if points else None
    return None


def facts(page: str) -> list[str]:
    """The counts the upgrade page's opening paragraph names, as sentences."""
    text = opening(page)
    out = []
    migrations = MIGRATIONS.search(text)
    if migrations and migrations.group("none"):
        out.append("The release has no migration.")
    elif migrations:
        count = migrations.group("count")
        out.append(f"The release has {count} migration{'' if count in ('1', 'one') else 's'}.")
    chart = CHART.search(text)
    if chart:
        out.append(f"The chart goes to {chart.group('chart')}.")
    cli = NEWEST_CLI.search(text)
    if cli:
        out.append(f"The hub names CLI {cli.group('cli')} as the newest CLI.")
    return out


def whats_new(source, ref: str, version: str) -> list[str]:
    for where in (ref, "HEAD"):
        text = source.read(where, "web/whats-new.json")
        if text is None:
            continue
        try:
            lines = json.loads(text)["releases"][version]["en"]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(lines, list) and all(isinstance(x, str) for x in lines):
            return lines
    return []


def title(kind: str, version: str) -> str:
    return f"maity hub {version}" if kind == "hub" else f"maity CLI {version}"


def blob(repo: str, tag: str, path: str) -> str:
    return f"https://github.com/{repo}/blob/{tag}/{path}"


def absolute_links(text: str, repo: str, tag: str) -> str:
    """Markdown links relative to CHANGELOG.md (the repository root) made absolute at the tag.

    A release page is not in the repository, so a relative link there leads nowhere.
    Inline code spans are left as they are: a link written there is text.
    """

    def absolute(found: re.Match[str]) -> str:
        return "](" + blob(repo, tag, found.group(1).removeprefix("./")) + ")"

    out, end = [], 0
    for span in CODE_SPAN.finditer(text):
        out += [RELATIVE_LINK.sub(absolute, text[end : span.start()]), span.group(0)]
        end = span.end()
    out.append(RELATIVE_LINK.sub(absolute, text[end:]))
    return "".join(out)


def changelog_line(source, ref: str, repo: str, tag: str, version: str | None) -> list[str]:
    text = source.read(ref, "CHANGELOG.md")
    if text is None:
        return []
    if version is None:
        return [f"The full list of changes is in the [changelog]({blob(repo, tag, 'CHANGELOG.md')})."]
    section = changelog_section(text, version)
    if section is None:
        return []
    link = blob(repo, tag, "CHANGELOG.md") + "#" + github_anchor(section[0])
    return [f"The full list of changes is in the [changelog]({link})."]


def hub_notes(source, version: str, ref: str, repo: str) -> str:
    tag = tag_of("hub", version)
    verbatim = source.read(ref, f"docs/upgrade/{version}.release.md")
    if verbatim is not None:
        return verbatim
    page = source.read(ref, f"docs/upgrade/{version}.md")
    section = changelog_section(source.read(ref, "CHANGELOG.md"), version)

    pulls = PULLS.search(opening(page)) if page else None
    if pulls:
        head = (
            f"{title('hub', version)}: everything merged since {pulls.group('since')}, "
            f"{pulls.group('count')} pull requests."
        )
    elif section and section[1]:
        head = f"{title('hub', version)}, released {section[1]}."
    else:
        head = f"{title('hub', version)}."
    out = [head, ""]

    new = whats_new(source, ref, version)
    if new:
        out += ["## What's new", ""] + [f"- {line}" for line in new] + [""]

    if page is not None:
        out += ["## Before you upgrade", ""]
        points = running_hub_points(page)
        if points:
            out += [points[0], ""] + [f"- **{p}**" for p in points[1]] + [""]
        stated = facts(page)
        if stated:
            out += [" ".join(stated), ""]
        guide = f"docs/upgrade/{version}.md"
        out += [f"**Read the upgrade guide first:** [{guide}]({blob(repo, tag, guide)})", ""]

    out += [
        "## Get it",
        "",
        f"- PyPI: `pip install maity-hub=={version}`. "
        f"Project page: https://pypi.org/project/maity-hub/{version}/",
        f"- Container image: `{IMAGE}:{version}`, built from the same tag",
        "",
    ]
    out += changelog_line(source, ref, repo, tag, version)
    return "\n".join(out).rstrip("\n") + "\n"


def cli_notes(source, version: str, ref: str, repo: str) -> str:
    tag = tag_of("cli", version)
    before = previous_tag(source, "cli", version)
    shown = set(cli_bullets(source, before)) if before else set()
    new = []
    for bullet in cli_bullets(source, ref):
        if bullet not in shown and bullet not in new:
            new.append(bullet)

    since = f" since {before[len('cli-v'):]}" if before else ""
    head = f"{title('cli', version)}: the changes{since}." if before else f"{title('cli', version)}."
    out = [head, ""]
    out += ["## What's new", ""]
    if new:
        out += [f"- {absolute_links(b, repo, tag)}" for b in new]
    else:
        out.append(f"No change for the CLI or the runner in the changelog{since}.")
    out += ["", "## Get it", ""]
    out.append(
        f"- PyPI: `pip install maity=={version}`. Project page: https://pypi.org/project/maity/{version}/"
    )
    runner = "maity-runner"
    if source.read(ref, "cli/runner/pyproject.toml") is not None:
        out.append(
            f"- PyPI: `pip install {runner}=={version}`. "
            f"Project page: https://pypi.org/project/{runner}/{version}/"
        )
    out.append("")
    out += changelog_line(source, ref, repo, tag, None)
    return "\n".join(out).rstrip("\n") + "\n"


def flags(kind: str, version: str, backfill: bool, latest_now: str = "") -> list[str]:
    """The options for `gh release create`.

    latest_now is the tag of the release marked latest now ("" for none): a
    final hub version is marked latest only when it is higher than that one,
    so a job that runs late, or again, does not move the mark back.
    """
    out = ["--prerelease"] if is_prerelease(version) else []
    if backfill or kind == "cli" or is_prerelease(version) or not_higher(version, latest_now):
        out.append("--latest=false")
    else:
        out.append("--latest")
    return out


def not_higher(version: str, latest_now: str) -> bool:
    """True when latest_now is a hub tag of this version or a higher one, compared as versions.

    It fails closed: a version or a latest_now it cannot read counts as not higher, so
    the release is not marked latest. No latest release ("") and a CLI tag do not hold
    the hub's mark back.
    """
    mine = version_key(version)
    if mine is None:
        return True
    if latest_now == "" or (
        latest_now.startswith("cli-v") and version_key(latest_now[5:]) is not None
    ):
        return False
    now = version_key(latest_now[1:]) if latest_now.startswith("v") else None
    return now is None or mine <= now


def main(argv: list[str] | None = None, source=None) -> int:
    parser = argparse.ArgumentParser(prog="release_notes.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("kind", choices=["hub", "cli"])
    parser.add_argument("version")
    parser.add_argument("--ref", help="read the files at this git ref (default: the tag)")
    parser.add_argument("--part", choices=["notes", "title", "flags"], default="notes")
    parser.add_argument("--backfill", action="store_true", help="no release is marked latest")
    parser.add_argument("--repo", default=REPO, help=f"owner/name for the links (default {REPO})")
    parser.add_argument(
        "--latest-now",
        default="",
        help="the tag of the release marked latest now; only a higher final hub version is marked",
    )
    args = parser.parse_args(argv)
    if version_key(args.version) is None:
        print(f"version {args.version!r} is not like 0.1.5 or 0.1.0a4", file=sys.stderr)
        return 2
    if args.part == "title":
        print(title(args.kind, args.version))
        return 0
    if args.part == "flags":
        print(" ".join(flags(args.kind, args.version, args.backfill, args.latest_now)))
        return 0
    source = source or Git()
    ref = args.ref or tag_of(args.kind, args.version)
    if source.read(ref, "CHANGELOG.md") is None:
        print(f"{ref}: no CHANGELOG.md there (is the tag fetched?)", file=sys.stderr)
        return 1
    make = hub_notes if args.kind == "hub" else cli_notes
    sys.stdout.write(make(source, args.version, ref, args.repo))
    return 0


if __name__ == "__main__":
    sys.exit(main())
