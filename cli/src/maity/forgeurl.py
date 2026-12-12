"""The shapes of a forge's pull (merge) request URL that `maity link add` and `maity report`
recognise (docs/api.md §6.13, §17.4.1).

Only the shape is read here. Which host is GitLab, and whether a URL names the project's own
repository, is the hub's to decide (its read list and §6.13's rules): a GitLab merge request
URL is recognised on any host, and the hub refuses one it does not take with
`invalid` (`details.fields.forge_url`). Standard library only, no network.
"""

from __future__ import annotations

import re

# A segment of a GitLab project path as §6.1 takes one: 1 to 255 of `A-Z a-z 0-9 . _ -`, not
# `.` or `..`, not `-` (a page under a project, `…/proj/-/tree/main`), and not ending in `.git`
# or `.atom` in any case (the hub stores a repository URL without the clone suffix, and builds
# a merge request's URL from what it stored). Every segment matched is followed by a `/`.
_GITLAB_SEGMENT = r"(?!(?:\.|\.\.|-)/)(?![^/]*\.(?i:git|atom)/)[A-Za-z0-9._-]{1,255}"

# `https://{host}/{path}/-/merge_requests/{iid}`, the path 2 to 22 segments (§6.1: a group,
# up to twenty subgroups and the project), one optional trailing `/`, no port, user, query or
# fragment. Group 1 is the path, group 2 the iid.
GITLAB_MERGE_REQUEST = re.compile(
    rf"https://[A-Za-z0-9.-]+/((?:{_GITLAB_SEGMENT}/){{2,22}})-/merge_requests/([0-9]+)/?",
    re.ASCII,
)


def gitlab_merge_request(url: str) -> tuple[str, int] | None:
    """`(path, iid)` of a GitLab merge request URL, the path as written; None for anything
    else, a GitLab issue (`/-/issues/{n}`) or commit (`/-/commit/{sha}`) included."""
    match = GITLAB_MERGE_REQUEST.fullmatch(url)
    if match is None:
        return None
    return match.group(1).removesuffix("/"), int(match.group(2))
