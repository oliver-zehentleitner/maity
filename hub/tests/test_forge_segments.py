"""docs/api.md §6.1 and §16.9: one segment rule and one DNS-name rule.

`stored_repository_url` and `valid_repository` take a segment of a repository's path by
the same rule (`forge.valid_segment`); a repository URL's host and a person's hosts by the
same DNS-name rule (`forge.dns_name`). These tests hold the paths to that: each edge case
gets the same answer from each.
"""

from __future__ import annotations

import pytest

from maity_hub import forge, person_links

SEGMENTS = {
    # segment: whether it is a segment of a repository's path
    "acme": True,
    "Acme": True,
    "ACME": True,
    "a": True,
    "a-b_c.d": True,
    "-a": True,
    "a-": True,
    ".a": True,
    "a.": True,
    "_": True,
    "...": True,
    "a" * 255: True,
    "a" * 256: False,
    "": False,
    ".": False,
    "..": False,
    "a.git": False,
    "a.GIT": False,
    "a.Git": False,
    ".git": False,
    "a.atom": False,
    "a.ATOM": False,
    "a.git.x": True,
    "agit": True,
    "a%20b": False,
    "a b": False,
    "a\tb": False,
    "é": False,
    "aK": False,  # KELVIN SIGN, which `str.lower` maps to ASCII "k"
    "a+b": False,
    "a~b": False,
    "a:b": False,
    "a@b": False,
    "a?b": False,
    "a#b": False,
}


def _stores(url: str) -> bool:
    try:
        forge.stored_repository_url(url)
    except forge.RepositoryURLError:
        return False
    return True


@pytest.mark.parametrize("segment", list(SEGMENTS), ids=lambda s: repr(s[:12]) + f"/{len(s)}")
def test_both_paths_take_a_segment_alike(segment: str) -> None:
    """As the owner on github.com (two segments) and as a group on another host (deep path),
    and as the name where no `.git` is stripped first: the URL is stored exactly when the
    segment is valid, and `valid_repository` says the same of `owner/name`."""
    valid = SEGMENTS[segment]
    assert forge.valid_segment(segment) is valid
    assert forge.valid_repository(f"{segment}/name") is valid
    assert forge.valid_repository(f"owner/{segment}") is valid
    assert _stores(f"https://github.com/{segment}/name") is valid
    assert _stores(f"https://gitlab.example.org/{segment}/sub/proj") is valid
    if not segment.endswith(".git"):
        # A lower-case `.git` ending the last segment is the clone suffix (§6.1, step 3),
        # which the URL check drops before the segment rule.
        assert _stores(f"https://github.com/owner/{segment}") is valid


def test_the_dash_is_a_segment_and_its_url_a_page() -> None:
    """`-` passes the segment rule on both paths; a URL with it is refused afterwards, as a
    page under a GitLab project (§6.1), not by the segment rule."""
    assert forge.valid_segment("-") and forge.valid_repository("-/name")
    with pytest.raises(forge.RepositoryURLError) as refused:
        forge.stored_repository_url("https://gitlab.com/group/proj/-/tree/main")
    assert refused.value.hint == "page_address"
    with pytest.raises(forge.RepositoryURLError) as refused:
        forge.stored_repository_url("https://github.com/-/name")
    assert refused.value.hint == "page_address"


def test_a_lower_case_git_suffix_is_dropped_once_from_the_last_segment_only() -> None:
    assert forge.stored_repository_url("https://github.com/owner/name.git") == (
        "https://github.com/owner/name"
    )
    assert not forge.valid_repository("owner/name.git")
    assert not _stores("https://github.com/owner/name.git.git")
    assert not _stores("https://github.com/owner.git/name")


_LONGEST = ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61])
HOSTS = {
    # host: whether it is a DNS name
    "example.org": True,
    "a.b": True,
    "a-b.example.org": True,
    "1.2.3.example": True,
    "xn--bcher-kva.example": True,
    "a" * 63 + ".org": True,
    "a" * 64 + ".org": False,
    _LONGEST: True,
    _LONGEST + "d": False,
    "example": False,
    "localhost": False,
    "example.org.": False,
    ".example.org": False,
    "a..b": False,
    "-a.org": False,
    "a-.org": False,
    "a.-org": False,
    "ex_ample.org": False,
    "1.2.3.4": False,
    "example.123": False,
    "example.org:443": False,
    "user@example.org": False,
    "[::1]": False,
    "": False,
}
# Only a repository URL refuses `localhost` and the names under it.
LOCAL = ["example.localhost", "a.b.localhost"]


@pytest.mark.parametrize("host", list(HOSTS) + LOCAL, ids=lambda h: repr(h[:16]) + f"/{len(h)}")
def test_a_repository_url_and_a_person_s_links_take_a_host_alike(host: str) -> None:
    """A repository URL's host and a Bluesky handle, a Mastodon name's host and a website's
    host: each is taken exactly when it is a DNS name, and a repository URL's also not under
    `localhost`. Upper case is lower-cased first everywhere."""
    name = HOSTS.get(host, True)
    for written in (host, host.upper()):
        assert forge.dns_name(written.lower()) is name
        assert forge.dns_host(written.lower()) is (name and host not in LOCAL)
        assert _stores(f"https://{written}/owner/name") is (name and host not in LOCAL)
        assert (person_links.normalised("bluesky", written) is not None) is name
        assert (person_links.normalised("mastodon", f"@user@{written}") is not None) is name
        if len(host) < person_links.WEBSITE_MAX - len("https:///"):
            assert (person_links.website_problem(f"https://{written}/") is None) is name
