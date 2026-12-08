"""One reading of a repository URL (`maity.repourl`) behind the three wrappers that used to parse
it each their own way: the runner's `normalise_repository`, the join check's `repository_key` and
`maity report`'s `remote_host` (cli/context/runner.md). Every row holds for all three."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from conftest import git
from maity_runner import config

from maity import gitfacts, repourl

NT = os.name == "nt"

# (value, the key all three compare by or None for no host, the host `remote_host` gives).
# `remote_host` reads a Git remote, and git reads a bare `host/owner/name` as a local path.
TABLE: list[tuple[str, str | None, str | None]] = [
    ("https://github.com/o/n", "github.com/o/n", "github.com"),
    # .git, a trailing slash and an uppercase host, alone and together
    ("https://github.com/o/n.git", "github.com/o/n", "github.com"),
    ("https://github.com/o/n/", "github.com/o/n", "github.com"),
    ("https://GitHub.com/o/n.git/", "github.com/o/n", "github.com"),
    ("HTTPS://GITHUB.COM/O/N", "github.com/O/N", "github.com"),
    ("  github.com/o/n.git/  ", "github.com/o/n", None),
    # user@: dropped, a password with it
    ("ssh://git@github.com/o/n.git", "github.com/o/n", "github.com"),
    ("https://x-access-token:secret@github.com/o/n", "github.com/o/n", "github.com"),
    ("user@github.com/o/n", "github.com/o/n", None),
    # the scp form
    ("git@github.com:o/n.git", "github.com/o/n", "github.com"),
    ("git@GitHub.com:o/n/", "github.com/o/n", "github.com"),
    ("host-alias:b.git", "host-alias/b", "host-alias"),
    # a port: kept, so the same path on another port is another repository
    ("http://user@Git.Example:8443/o/n.git/", "git.example:8443/o/n", "git.example"),
    ("ssh://git@gitlab.example:2222/a/b", "gitlab.example:2222/a/b", "gitlab.example"),
    ("gitlab.example:2222/a/b", "gitlab.example:2222/a/b", "gitlab.example"),
    ("ssh://git@[::1]:22/a/b", "[::1]:22/a/b", "::1"),
    ("git@gitlab.example:2222/a/b", "gitlab.example:2222/a/b", "gitlab.example"),
    # digits with one segment after them are an owner, not a port
    ("git@github.com:1234/n.git", "github.com/1234/n", "github.com"),
    ("https://github.com:99999/o/n", None, None),
    # bare entries keep the case of owner and name, and the owner-wide wildcard
    ("github.com/o/n", "github.com/o/n", None),
    ("github.com/O/N", "github.com/O/N", None),
    ("github.com/o/*", "github.com/o/*", None),
    # no host
    ("/srv/git/b.git", None, None),
    ("https:///a/b.git", None, None),
    ("", None, None),
    # a drive path is a local path on Windows; elsewhere git reads `C:` as a host, as here
    ("C:\\Users\\a\\b.git", None if NT else "c/\\Users\\a\\b", None if NT else "c"),
    ("C:/Users/a/b.git", None if NT else "c/Users/a/b", None if NT else "c"),
    # the authority of a URL ends at `?`, `#` or a backslash, as for `urllib.parse.urlsplit`
    # and git: no host comes from after one of them
    ("https://evil.com?@github.com/o/n", "evil.com/?@github.com/o/n", "evil.com"),
    ("https://evil.com#@github.com/o/n", "evil.com/#@github.com/o/n", "evil.com"),
    ("https://evil.com\\@github.com/o/n", "evil.com/\\@github.com/o/n", "evil.com"),
    # only a scheme at the start makes a URL; a `://` in a local path or an scp path does not
    ("/srv/git/x://github.com/o/n", None, None),
    ("://github.com/o/n", None, None),
    ("git@evil.com:foo://github.com/o/n", "evil.com/foo://github.com/o/n", "evil.com"),
    ("ext::foo://github.com/o/n", "ext/:foo://github.com/o/n", "ext"),
    # a `.git` that is a segment of its own stays, rather than being cleaned into `o/n`
    ("github.com/o/n/.git", "github.com/o/n/.git", None),
    ("https://github.com/o/n/.git", "github.com/o/n/.git", "github.com"),
    ("github.com/o/n//.git", "github.com/o/n//.git", None),
    # a port with an embedded newline is no port
    ("https://github.com:22\n/o/n", None, None),
    ("git@github.com:22\n/o/n", None, None),
    ("github.com:22\n/o/n", None, None),
    # a relative local path names no host
    ("./o/n", None, None),
    ("../o/n", None, None),
]


@pytest.mark.parametrize(("value", "key", "host"), TABLE)
def test_all_three_wrappers_read_a_repository_alike(
    value: str, key: str | None, host: str | None
) -> None:
    assert repourl.normalise(value) == key
    assert config.normalise_repository(value) == (key if key is not None else value.strip())
    where, _, path = (key or "").partition("/")
    assert gitfacts.repository_key(value) == ((where, path) if key else ("", value.strip()))
    assert gitfacts.remote_host(value) == host


# (entry, refused with this text or None for accepted) for a `[repositories.*]` key; the
# wildcard only in `limits.repositories`.
ENTRIES: list[tuple[str, str | None]] = [
    ("github.com/o/n", None),
    ("git@github.com:o/n.git", None),
    ("https://GitHub.com/o/n/", None),
    ("gitlab.example:2222/o/n", None),
    ("github.com/o", "found 1 path segment(s)"),
    ("git@github.com:group/sub/n", "found 3 path segment(s)"),
    ("github.com/o/..", "'..' is no owner or name"),
    ("github.com/./n", "'.' is no owner or name"),
    ("github.com/o/n.atom", "do not end in `.git` or `.atom`"),
    ("github.com/o/n.git.git", "do not end in `.git` or `.atom`"),
    ("github.com/o/n?x=1", "`?`"),
    ("github.com/o/n%2f", "`%`"),
    ("github.com/o/n+", "letters, digits, `.`, `_` and `-` only"),
    ("github.com/o/" + "n" * 256, "(1 to 255)"),
    ("github_com/o/n", "is not a host name"),
    ("/srv/git/n", "no host"),
    ("github.com:0/o/n", "no host"),
    ("github.com/o/*", "no wildcard here"),
    ("/srv/git/x://github.com/o/n", "no host"),
    ("github.com/o/n/.git", "found 3 path segment(s)"),
    ("./o/n", "no host"),
    ("../o/n", "no host"),
    (".github.com/o/n", "is not a host name"),
    ("a..b/o/n", "is not a host name"),
]


@pytest.mark.parametrize(("entry", "refused"), ENTRIES)
def test_an_entry_is_refused_with_what_is_wrong(entry: str, refused: str | None) -> None:
    wrong = repourl.problem(entry)
    assert (wrong is None) if refused is None else (wrong is not None and refused in wrong)


def test_the_owner_wide_wildcard_only_for_the_whole_name() -> None:
    assert repourl.problem("github.com/o/*", wildcard=True) is None
    # `*.git` is no name `*`: the `.git` of a segment that is only `*.git` is not dropped.
    assert "only for the whole name" in (repourl.problem("github.com/o/*.git", wildcard=True) or "")
    assert repourl.problem("git@github.com:o/*", wildcard=True) is None
    assert "only for the whole name" in (repourl.problem("github.com/o/n*", wildcard=True) or "")
    assert "letters, digits" in (repourl.problem("github.com/*/*", wildcard=True) or "")


def test_the_join_check_keeps_the_port(clone: Path) -> None:
    expected = "https://gitlab.example/acme/widget"
    git(clone, "config", "--unset-all", f"url.{clone.parent / 'remote.git'}.insteadOf")
    git(clone, "remote", "set-url", "origin", "ssh://git@gitlab.example:2222/acme/widget.git")
    assert gitfacts.repository_mismatch(clone, expected) == "origin"
    git(clone, "remote", "set-url", "origin", "git@GitLab.example:acme/widget.git")
    assert gitfacts.repository_mismatch(clone, expected) is None
