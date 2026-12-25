"""One grammar for a repository URL (`maity.repourl`) behind the three wrappers that used to
parse it each their own way: the runner's `normalise_repository` reads a configuration entry
(`repourl.parse`), the join check's `repository_key` and `maity report`'s `remote_host` read a
Git remote by its transport (`repourl.remote`), cli/context/runner.md."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from conftest import git
from maity_runner import config, workspace

from maity import gitfacts, repourl

NT = os.name == "nt"

# (value, the key a configuration entry compares by, the key a Git remote compares by, the
# host `remote_host` gives); None for no repository. The two readings differ only where git
# reads a value otherwise than the runner's configuration: a bare `host/owner/name` is a local
# path to git, and in git's scp form the digits after the colon are path, not a port.
TABLE: list[tuple[str, str | None, str | None, str | None]] = [
    ("https://github.com/o/n", "github.com/o/n", "github.com/o/n", "github.com"),
    # .git, a trailing slash and an uppercase host, alone and together
    ("https://github.com/o/n.git", "github.com/o/n", "github.com/o/n", "github.com"),
    ("https://github.com/o/n/", "github.com/o/n", "github.com/o/n", "github.com"),
    ("https://GitHub.com/o/n.git/", "github.com/o/n", "github.com/o/n", "github.com"),
    ("HTTPS://GITHUB.COM/O/N", "github.com/O/N", "github.com/O/N", "github.com"),
    ("  github.com/o/n.git/  ", "github.com/o/n", None, None),
    (
        "https://example.org/team/project.git",
        "example.org/team/project",
        "example.org/team/project",
        "example.org",
    ),
    # user@: dropped, a password with it
    ("ssh://git@github.com/o/n.git", "github.com/o/n", "github.com/o/n", "github.com"),
    (
        "https://x-access-token:secret@github.com/o/n",
        "github.com/o/n",
        "github.com/o/n",
        "github.com",
    ),
    ("user@github.com/o/n", "github.com/o/n", None, None),
    # the scp form
    ("git@github.com:o/n.git", "github.com/o/n", "github.com/o/n", "github.com"),
    ("git@GitHub.com:o/n/", "github.com/o/n", "github.com/o/n", "github.com"),
    ("host-alias:b.git", "host-alias/b", "host-alias/b", "host-alias"),
    # a port in a URL: kept, so the same path on another port is another repository
    (
        "http://user@Git.Example:8443/o/n.git/",
        "git.example:8443/o/n",
        "git.example:8443/o/n",
        "git.example",
    ),
    (
        "ssh://git@gitlab.example:2222/a/b",
        "gitlab.example:2222/a/b",
        "gitlab.example:2222/a/b",
        "gitlab.example",
    ),
    ("ssh://git@[::1]:22/a/b", "[::1]:22/a/b", "[::1]:22/a/b", "::1"),
    # digits after the colon: a port in a configuration entry when two segments follow them,
    # as the runner has always read its entries; path in a Git remote, as git reads it
    (
        "gitlab.example:2222/a/b",
        "gitlab.example:2222/a/b",
        "gitlab.example/2222/a/b",
        "gitlab.example",
    ),
    (
        "git@gitlab.example:2222/a/b",
        "gitlab.example:2222/a/b",
        "gitlab.example/2222/a/b",
        "gitlab.example",
    ),
    ("git@github.com:1234/n.git", "github.com/1234/n", "github.com/1234/n", "github.com"),
    ("https://github.com:99999/o/n", None, None, None),
    # bare entries keep the case of owner and name, and the owner-wide wildcard
    ("github.com/o/n", "github.com/o/n", None, None),
    ("github.com/O/N", "github.com/O/N", None, None),
    ("github.com/o/*", "github.com/o/*", None, None),
    # no host
    ("/srv/git/b.git", None, None, None),
    ("https:///a/b.git", None, None, None),
    ("file:///srv/git/o/n", None, None, None),
    ("", None, None, None),
    # a drive path: a local path for a configuration entry everywhere, and for a Git remote on
    # Windows; elsewhere git reads `C:` as a host, as here
    ("C:/Users/a/b.git", None, None if NT else "c//Users/a/b", None if NT else "c"),
    # syntax is checked before anything is normalised, and an ambiguous value names no
    # repository: whitespace or a control character, `?`, `#`, a backslash or `%` anywhere
    ("https://evil.com?@github.com/o/n", None, None, None),
    ("https://evil.com#@github.com/o/n", None, None, None),
    ("https://evil.com\\@github.com/o/n", None, None, None),
    ("C:\\Users\\a\\b.git", None, None, None),
    ("https://github.com/o/n?x=1", None, None, None),
    ("https://github.com/o%2fn", None, None, None),
    # only a known transport at the start makes a URL; a `://` elsewhere, or git's
    # `transport::address` helper form, names no repository
    ("/srv/git/x://github.com/o/n", None, None, None),
    ("://github.com/o/n", None, None, None),
    ("git@evil.com:foo://github.com/o/n", None, None, None),
    ("ext::foo://github.com/o/n", None, None, None),
    ("ext::ssh://git@github.com/o/n", None, None, None),
    ("foo://github.com/o/n", None, None, None),
    # the user info is checked whole before it is dropped: one `@`, RFC 3986 characters only
    ("https://a@b@github.com/o/n", None, None, None),
    ("https://@github.com/o/n", None, None, None),
    ("https://u[x]@github.com/o/n", None, None, None),
    ("git@b@github.com:o/n", None, None, None),
    ("x:y@github.com/o/n", None, None, None),
    ("github.com/o@evil.com/n", None, None, None),
    # a host is a name or a valid bracketed IPv6 address; a port is 1 to 65535 in ASCII digits
    ("https://[abc]/o/n", None, None, None),
    ("https://a[b]/o/n", None, None, None),
    ("https://github.com:/o/n", None, None, None),
    ("https://github.com:0/o/n", None, None, None),
    ("https://github.com:+22/o/n", None, None, None),
    ("https://github.com:22\n/o/n", None, None, None),
    ("git@github.com:22\n/o/n", None, None, None),
    ("github.com:22\n/o/n", None, None, None),
    ("github.com:0/o/n", None, "github.com/0/o/n", "github.com"),
    # a `.git` or a `/` is removed only where it ends the path: segments are never merged
    ("github.com/o/n/.git", "github.com/o/n/.git", None, None),
    ("https://github.com/o/n/.git", "github.com/o/n/.git", "github.com/o/n/.git", "github.com"),
    ("github.com/o/n//.git", "github.com/o/n//.git", None, None),
    ("https://github.com/o/n//", "github.com/o/n/", "github.com/o/n/", "github.com"),
    ("https://github.com//o/n", "github.com//o/n", "github.com//o/n", "github.com"),
    # a relative local path names no host
    ("./o/n", None, None, None),
    ("../o/n", None, None, None),
    ("./team/project", None, None, None),
    ("~/team/project", None, None, None),
    # a Git remote is read as git has it, raw: whitespace or a newline around it names no
    # repository (a configuration entry may carry surrounding spaces, as TOML holds them)
    (" https://github.com/o/n", "github.com/o/n", None, None),
    ("https://github.com/o/n\n", "github.com/o/n", None, None),
    ("git@github.com:o/n ", "github.com/o/n", None, None),
    ("\tgit@github.com:o/n", "github.com/o/n", None, None),
    # git's `helper::address` form names no repository in any position, a bracketed IPv6
    # host after it included; a bracketed IPv6 host in the scp form stays a host
    ("ext::sh@[::1]:o/n", None, None, None),
    ("http::user@[::1]:o/n", None, None, None),
    ("foo::git@[2001:db8::1]:o/n", None, None, None),
    ("::git@[::1]:o/n", None, None, None),
    ("ext::git@github.com:o/n", None, None, None),
    ("user:x@[::1]:o/n", None, None, None),
    ("git@[2001:db8::1]:o/n", "[2001:db8::1]/o/n", "[2001:db8::1]/o/n", "2001:db8::1"),
    ("git@[2001:DB8::1]:o/n.git", "[2001:db8::1]/o/n", "[2001:db8::1]/o/n", "2001:db8::1"),
    ("[::1]:o/n", "[::1]/o/n", "[::1]/o/n", "::1"),
]


@pytest.mark.parametrize(("value", "entry", "remote", "host"), TABLE)
def test_the_wrappers_read_a_repository_by_one_grammar(
    value: str, entry: str | None, remote: str | None, host: str | None
) -> None:
    assert repourl.normalise(value) == entry
    assert config.normalise_repository(value) == (entry if entry is not None else value.strip())
    assert repourl.remote_key(value) == remote
    where, _, path = (remote or "").partition("/")
    assert gitfacts.repository_key(value) == ((where, path) if remote else ("", value))
    assert gitfacts.remote_host(value) == host


def test_a_trailing_newline_is_no_port_for_a_direct_caller() -> None:
    """The digits are matched whole, not up to a newline `$` would let through."""
    assert repourl.parse("gitlab.example:22\n/a/b") is None
    assert repourl.remote("ssh://git@gitlab.example:22\n/a/b") is None
    assert repourl.parse("gitlab.example:22/a/b") == repourl.Repo("gitlab.example", 22, "a/b")


# (entry, refused with this text or None for accepted) for a `[repositories.*]` key; the
# wildcard only in `limits.repositories`.
ENTRIES: list[tuple[str, str | None]] = [
    ("github.com/o/n", None),
    ("git@github.com:o/n.git", None),
    ("https://GitHub.com/o/n/", None),
    ("gitlab.example:2222/o/n", None),
    ("github.com/o", "found 1 path segment(s)"),
    ("git@github.com:group/sub/n", "found 3 path segment(s)"),
    ("github.com/o/..", "'..' is no owner"),
    ("github.com/./n", "'.' is no owner"),
    ("github.com/o/n.atom", "end in `.git` or `.atom`"),
    ("github.com/o/n.git.git", "end in `.git` or `.atom`"),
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
    # an ordinary DNS host, and its .git form, against the local paths refused around it
    ("example.org/team/project", None),
    ("example.org/team/project.git", None),
    ("https://example.org/team/project.git", None),
    ("./team/project", "no host"),
    ("~/team/project", "no host"),
    ("C:/team/project", "no host"),
    ("file:///srv/team/project", "no host"),
    ("github.com/o/n//", "found 3 path segment(s)"),
    ("github.com//o/n", "found 3 path segment(s)"),
    ("github.com/o/.git", "end in `.git` or `.atom`"),
    ("https://a@b@github.com/o/n", "no host"),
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


# The hub's own rule for a repository's path (hub/src/maity_hub/forge.py `TWO_SEGMENTS` and
# `stored_repository_url`, hub/src/maity_hub/gitlab.py `PATH_SEGMENTS`): exactly two segments
# on github.com and bitbucket.org, 2 to 22 on every other host.
DEEP = "/".join(f"g{i}" for i in range(1, 22))  # 21 segments of groups
SEGMENT_RULE: list[tuple[str, str | None]] = [
    ("github.com/o/n", None),
    ("bitbucket.org/o/n", None),
    ("https://GitHub.com/o/sub/n", "expected owner/name after the host, found 3"),
    ("bitbucket.org/o/sub/n", "expected owner/name after the host, found 3"),
    ("https://BitBucket.ORG/o/sub/n.git", "expected owner/name after the host, found 3"),
    ("gitlab.com/g/sub/n", None),
    ("https://gitlab.com/g/sub/n.git", None),
    ("git@gitlab.com:g/sub/n.git", None),
    ("ssh://git@gitlab.example/g/sub/sub2/n", None),
    ("example.org/a/b/c", None),
    (f"gitlab.com/{DEEP}/n", None),  # 22 segments
    (f"gitlab.com/{DEEP}/g22/n", "expected 2 to 22 path segments after the host"),  # 23
    (f"gitlab.com/{DEEP}/g22/n", "found 23"),
    ("gitlab.com/g", "expected 2 to 22 path segments after the host"),
    ("gitlab.com/g/-/n", "'-' is no owner, group or name"),
    ("gitlab.com/g/n/-", "'-' is no owner, group or name"),
    ("gitlab.com/g//n", "an empty path segment"),
    ("gitlab.com/g/./n", "'.' is no owner"),
    ("gitlab.com/g/../n", "'..' is no owner"),
    ("gitlab.com/g.git/sub/n", "end in `.git` or `.atom`"),
    ("gitlab.com/g/sub.atom/n", "end in `.git` or `.atom`"),
    ("gitlab.com/g/s+b/n", "letters, digits, `.`, `_` and `-` only"),
    ("gitlab.com/g/sub/*", "no wildcard here"),
    ("gitlab.com/g/n/tree/main/x", None),  # 5 segments: the hub stores it as a project too
]


@pytest.mark.parametrize(("entry", "refused"), SEGMENT_RULE)
def test_the_path_takes_the_hubs_segment_rule(entry: str, refused: str | None) -> None:
    wrong = repourl.problem(entry)
    assert (wrong is None) if refused is None else (wrong is not None and refused in wrong), wrong


def test_the_segment_count_is_the_hubs() -> None:
    assert repourl.TWO_SEGMENTS == frozenset({"github.com", "bitbucket.org"})
    assert repourl.PATH_SEGMENTS == (2, 22)
    for host in ("github.com", "bitbucket.org"):
        assert [n for n in range(30) if repourl.segments_ok(host, n)] == [2]
    for host in ("gitlab.com", "gitlab.example", "example.org", "github.example"):
        assert [n for n in range(30) if repourl.segments_ok(host, n)] == list(range(2, 23))


def test_the_wildcard_is_the_whole_last_segment_of_a_group_path() -> None:
    assert repourl.problem("gitlab.com/g/sub/*", wildcard=True) is None
    assert repourl.problem("https://gitlab.com/g/sub/*", wildcard=True) is None
    assert repourl.problem("gitlab.com/g/*", wildcard=True) is None
    # `*` counts as a segment: 22 with it pass, 23 do not.
    assert repourl.problem(f"gitlab.com/{DEEP}/*", wildcard=True) is None
    assert "found 23" in (repourl.problem(f"gitlab.com/{DEEP}/g22/*", wildcard=True) or "")
    assert "only for the whole name" in (repourl.problem("gitlab.com/g/*/n", wildcard=True) or "")
    assert "letters, digits" in (repourl.problem("gitlab.com/*/sub/*", wildcard=True) or "")
    assert "only for the whole name" in (repourl.problem("gitlab.com/g/sub*", wildcard=True) or "")
    assert "letters, digits" in (repourl.problem("gitlab.com/*/*", wildcard=True) or "")
    assert "'-' is no owner" in (repourl.problem("gitlab.com/g/-/*", wildcard=True) or "")
    # github.com keeps owner/*: a deeper wildcard is a path of three segments there.
    assert "found 3" in (repourl.problem("github.com/o/sub/*", wildcard=True) or "")
    assert "found 1" in (repourl.problem("gitlab.com/*", wildcard=True) or "")


def _stored(n: int, host: str = "gitlab.example") -> str:
    """`host/<path>` whose stored URL on the hub, `https://` + it, is `n` characters long."""
    left = n - len(f"https://{host}/")
    segments: list[str] = []
    while left > 0:
        if segments:
            left -= 1  # the slash
        segments.append("a" * min(200, left))
        left -= len(segments[-1])
    value = f"{host}/" + "/".join(segments)
    assert len(f"https://{value}") == n
    return value


@pytest.mark.parametrize(
    "form",
    [
        "{}",
        "https://{}",
        "https://{}.git/",
        "ssh://git@{}",
        "git@{}",  # the scp form: the host's `/` becomes its `:`
        "https://user@{}",
    ],
)
def test_the_whole_is_no_longer_than_the_hub_stores(form: str) -> None:
    """The hub's `STORED_URL_MAX`, measured on `https://<host>/<path>` whatever the form:
    scheme, user and the `.git` and `/` that are dropped do not count (tsk-cqbk129nphbx)."""
    assert repourl.STORED_URL_MAX == 2048
    for n, ok in ((2048, True), (2049, False)):
        value = _stored(n)
        entry = form.format(value.replace("/", ":", 1) if form.startswith("git@") else value)
        wrong = repourl.problem(entry)
        if ok:
            assert wrong is None, (n, wrong)
        else:
            assert wrong is not None and "longer than the hub stores" in wrong, (n, wrong)
            assert "2049 characters, at most 2048" in wrong


def test_a_port_does_not_count_against_the_stored_length() -> None:
    """The hub stores no port: `host:2222/<path>` is measured as `https://host/<path>`."""
    value = _stored(2048)
    host, _, path = value.partition("/")
    assert repourl.problem(f"ssh://git@{host}:2222/{path}") is None
    assert repourl.problem(f"{host}:2222/{path}") is None
    longer = _stored(2049).partition("/")[2]
    assert "longer than the hub stores" in (repourl.problem(f"{host}:2222/{longer}") or "")


def test_a_wildcard_entry_is_measured_with_its_star() -> None:
    at = _stored(2048 - 2)  # and `/*`
    assert repourl.problem(f"{at}/*", wildcard=True) is None
    past = _stored(2048 - 1)
    assert "longer than the hub stores" in (repourl.problem(f"{past}/*", wildcard=True) or "")


def test_the_records_rule_is_problems_on_a_bare_lowercase_host_without_a_port() -> None:
    """`recorded`, the repository line of the runner's records (both readers and the push
    writer): `problem`'s rule on `host/<path>` alone; the full table runs through both
    readers in test_recorded_repository.py."""
    assert repourl.recorded("github.com/o/n") and repourl.recorded("gitlab.example/g/sub/n")
    assert repourl.recorded(_stored(2048)) and not repourl.recorded(_stored(2049))
    assert repourl.recorded("github.com/o/n.git")  # one `.git` on the whole value, as before
    for value in ("https://github.com/o/n", "git@github.com:o/n", "github.com:2222/o/n",
                  "GitHub.com/o/n", "github.com/o/sub/n", "github.com/o/..", "github.com/o/*",
                  "github.com/o/n/", ""):  # fmt: skip
        assert not repourl.recorded(value), value


def test_a_numeric_first_segment_in_the_scp_form_stays_a_port() -> None:
    """As before: in a configuration entry, digits after the colon followed by two segments
    or more are a port (docs/runners.md tells operators to write GitLab entries as https)."""
    assert repourl.normalise("gitlab.example:2222/g/sub/n") == "gitlab.example:2222/g/sub/n"
    assert repourl.problem("gitlab.example:2222/g/sub/n") is None
    assert repourl.normalise("https://gitlab.example/2222/sub/n") == "gitlab.example/2222/sub/n"


def test_the_join_check_keeps_the_port(clone: Path) -> None:
    expected = "https://gitlab.example/acme/widget"
    git(clone, "config", "--unset-all", f"url.{clone.parent / 'remote.git'}.insteadOf")
    git(clone, "remote", "set-url", "origin", "ssh://git@gitlab.example:2222/acme/widget.git")
    assert gitfacts.repository_mismatch(clone, expected) == "origin"
    git(clone, "remote", "set-url", "origin", "git@GitLab.example:acme/widget.git")
    assert gitfacts.repository_mismatch(clone, expected) is None


def test_the_clone_origin_is_compared_as_a_git_remote() -> None:
    """The runner's check that an existing clone's origin is the placement's repository reads
    both by their transport, and an origin that names no repository matches nothing else."""
    project = "https://github.com/o/n"
    assert workspace.same_origin("git@GitHub.com:o/n.git", project)
    assert workspace.same_origin("ssh://git@github.com/o/n", project)
    assert workspace.same_origin("/srv/git/n", "/srv/git/n")  # the same text
    # git reads the digits after an scp colon as path: not the repository on port 2222
    assert not workspace.same_origin(
        "git@gitlab.example:2222/o/n", "ssh://git@gitlab.example:2222/o/n"
    )
    assert not workspace.same_origin("https://evil.com?@github.com/o/n", project)
    assert not workspace.same_origin("https://a@b@github.com/o/n", project)
    assert not workspace.same_origin("/srv/git/x://github.com/o/n", project)
    assert not workspace.same_origin("github.com/o/n", project)  # a local path to git


def test_a_remote_with_surrounding_whitespace_matches_nothing_else() -> None:
    """A remote is compared as git holds it, raw: a space or a newline around a valid remote,
    or around a local path, makes it a value that names no repository and equals only its
    own exact text."""
    project = "https://github.com/o/n"
    for padded in (" " + project, project + "\n", "\t" + project, project + " "):
        assert workspace.same_origin(padded, padded)
        assert not workspace.same_origin(padded, project)
        assert not workspace.same_origin(project, padded)
        assert gitfacts.repository_key(padded) == ("", padded)
        assert gitfacts.repository_key(padded) != gitfacts.repository_key(project)
        assert gitfacts.remote_host(padded) is None
    local = "/srv/git/n"
    for other in (local + " ", " " + local, local + "\n"):
        assert not workspace.same_origin(other, local)
        assert not workspace.same_origin(local, other)
        assert gitfacts.repository_key(other) != gitfacts.repository_key(local)


def test_a_remote_helper_names_no_repository_in_any_position() -> None:
    """git's `helper::address` form is a transport helper, not a host, also where a bracketed
    IPv6 host follows; it never matches the repository on that host."""
    for helper in ("ext::sh@[::1]:o/n", "http::user@[::1]:o/n", "foo::git@[::1]:o/n"):
        assert repourl.remote(helper) is None
        assert repourl.parse(helper) is None
        assert repourl.problem(helper) is not None
        assert not workspace.same_origin(helper, "https://[::1]/o/n")
        assert not workspace.same_origin(helper, "ssh://git@[::1]/o/n")
    assert workspace.same_origin("git@[::1]:o/n", "ssh://git@[::1]/o/n")
