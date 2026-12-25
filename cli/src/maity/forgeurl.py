"""The shapes of a forge's pull (merge) request URL that `maity link add` and `maity report`
recognise (docs/api.md §6.13, §17.4.1).

Only the shape is read here. Which host is GitLab, and whether a URL names the project's own
repository, is the hub's to decide (its read list and §6.13's rules): a GitLab merge request
URL is recognised on any host, and the hub refuses one it does not take with
`invalid` (`details.fields.forge_url`). Standard library only, no network.
"""

from __future__ import annotations

import re

# A host as §6.1 takes one, in any case: DNS labels of letters, digits and inner `-`, two or
# more, no port; `dns_host` refuses an all-digit last label (an IPv4 address) and `localhost`.
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
DNS_HOST = rf"{_LABEL}(?:\.{_LABEL})+"
# A pull or merge request number the hub takes (§6.13): no leading zero, at most 2147483647.
NUMBER = r"[1-9][0-9]{0,9}"
NUMBER_MAX = 2**31 - 1


def dns_host(host: str) -> bool:
    """A DNS name of two labels or more, at most 253 characters, not an IPv4 address and not
    `localhost` or under it."""
    lower = host.lower()
    return (
        len(host) <= 253
        and re.fullmatch(DNS_HOST, host, re.ASCII) is not None
        and not lower.rsplit(".", 1)[-1].isdigit()
        and lower != "localhost"
        and not lower.endswith(".localhost")
    )


# A segment of a GitLab project path as §6.1 takes one: 1 to 255 of `A-Z a-z 0-9 . _ -`, not
# `.` or `..`, not `-` (a page under a project, `…/proj/-/tree/main`), and not ending in `.git`
# or `.atom` in any case (the hub stores a repository URL without the clone suffix, and builds
# a merge request's URL from what it stored). Every segment matched is followed by a `/`.
_GITLAB_SEGMENT = r"(?!(?:\.|\.\.|-)/)(?![^/]*\.(?i:git|atom)/)[A-Za-z0-9._-]{1,255}"

# `https://{host}/{path}/-/merge_requests/{iid}`, the path 2 to 22 segments (§6.1: a group,
# up to twenty subgroups and the project), one optional trailing `/`, no port, user, query or
# fragment. Group 1 is the host, group 2 the path, group 3 the iid.
GITLAB_MERGE_REQUEST = re.compile(
    rf"https://({DNS_HOST})/((?:{_GITLAB_SEGMENT}/){{2,22}})-/merge_requests/({NUMBER})/?",
    re.ASCII,
)


def number_of(text: str) -> int | None:
    """A pull or merge request number as the hub takes one (§6.13): 1 to 2147483647, no
    leading zero; None otherwise. `NUMBER` bounds the digits, so `int` never sees a long run."""
    value = int(text) if re.fullmatch(NUMBER, text, re.ASCII) else 0
    return value if 1 <= value <= NUMBER_MAX else None


# `https://{host}/{owner}/{repo}/pull/{n}`: github.com, or a GitHub Enterprise host gh reads
# (with its port, if it has one); one optional trailing `/`.
GITHUB_PULL_REQUEST = re.compile(
    rf"https://({DNS_HOST}(?::[0-9]{{1,5}})?)/([A-Za-z0-9._-]+/[A-Za-z0-9._-]+)/pull/({NUMBER})/?",
    re.ASCII,
)


def github_pull_request(url: str) -> tuple[str, str, int] | None:
    """`(host, owner/repo, number)` of a GitHub pull request URL, the host in lower case;
    None for anything else and for a number the hub would refuse."""
    match = GITHUB_PULL_REQUEST.fullmatch(url)
    if match is None or not dns_host(match.group(1).split(":", 1)[0]):
        return None
    number = number_of(match.group(3))
    if number is None:
        return None
    return match.group(1).lower(), match.group(2), number


def gitlab_merge_request(url: str) -> tuple[str, str, int] | None:
    """`(host, path, iid)` of a GitLab merge request URL, the host in lower case and the path
    as written; None for anything else, a GitLab issue (`/-/issues/{n}`) or commit
    (`/-/commit/{sha}`) included, and an iid the hub would refuse (0, a leading zero, past
    2147483647). The host is part of what names the merge request: the same path and iid on
    another GitLab is another merge request (cli/context/report.md, 8c58cebb)."""
    match = GITLAB_MERGE_REQUEST.fullmatch(url)
    if match is None or not dns_host(match.group(1)):
        return None
    iid = number_of(match.group(3))
    if iid is None:
        return None
    return match.group(1).lower(), match.group(2).removesuffix("/"), iid
