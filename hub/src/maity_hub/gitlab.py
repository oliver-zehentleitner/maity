"""The hub's reader of a GitLab project (docs/api.md §17.4.1, §11.1).

A GitLab project is read through `https://{host}/api/v4`, `{host}` the project's own host on
the operator's read list `MAITY_FORGE_HOSTS` with kind `gitlab` (§16.14). Every read here:

- goes through `outbound.read` (§11.1's transport rule: `https` on 443, the certificate
  verified against the system's store and the host name, one resolution, the checked address
  connected to, 10 seconds, the body capped), with no redirect followed at all;
- sends the token only to `https://{host}/api/v4` of that one host (`outbound.read`'s `host`);
- may reach a private, shared or unique local address only for a host the operator listed
  that is not `gitlab.com` (`outbound.operator_reachable`); loopback, unspecified,
  link-local and multicast stay refused for every host;
- counts against the token's budget (`forge.source_of`), which GitLab's `RateLimit-*`
  headers keep, by the same rules and shared with the other replicas as GitHub's;
- fails as `forge.ForgeUnavailableError` (the probe's `probe_unavailable`), never with
  GitLab's own text; a 404 is None.

GitLab answers a renamed or moved project under its old path too, without a redirect: so the
project is read first, and a `path_with_namespace` other than the stored one is
`repository_moved` (§11.4), as a redirect is. Known limits (§17.4.1): no path prefix
(`https://host/gitlab/…`) and no CA of the operator's.

The client reads; mapping GitLab's answers to the probe's fields is the probe's (card 4).
"""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from maity_hub import forge, outbound

KIND = "gitlab"
GITLAB_COM = "gitlab.com"  # read on global addresses only, listed by default or by name
API = "/api/v4"
ANSWER_CAP = forge.ANSWER_CAP
PAGE = 100
MAX_PAGES = 10
# A project's full path: a group, any subgroups and the project, 2 to 22 segments (§17.4.1).
PATH_SEGMENTS = (2, 22)
# What a refused read of `outbound` becomes: a redirect is a moved project (§11.4, §17.4.1);
# everything else is GitLab not answering, by its code alone.
_MOVED = "redirect_refused"


def listed(host: str, hosts: Iterable[tuple[str, str]]) -> bool:
    """Whether `host` is on the operator's read list with kind `gitlab` (§16.14)."""
    return any(name == host and kind == KIND for name, kind in hosts)


def operator_host(host: str) -> bool:
    """Whether a listed host may be read on a private, shared or unique local address: every
    listed host but `gitlab.com`, which never is, by default or listed by name (§17.4.1)."""
    return host != GITLAB_COM


def valid_path(path: str) -> bool:
    """A project's full path as the hub reads it: 2 to 22 segments, each a `forge.valid_segment`."""
    segments = path.split("/")
    low, high = PATH_SEGMENTS
    return low <= len(segments) <= high and all(forge.valid_segment(s) for s in segments)


def _quoted(value: str) -> str:
    """One path parameter of the API, every reserved character encoded, `/` included."""
    return urllib.parse.quote(value, safe="")


class GitLab:
    """Reads of one GitLab project, `path` on `host`, with the project's `token`."""

    def __init__(self, host: str, path: str, token: str, hosts: Iterable[tuple[str, str]]) -> None:
        """`hosts` is the operator's read list (`config.forge_hosts`). A host that is not on
        it as `gitlab` is refused before anything is sent (`host_not_listed`), and so is a
        path that names no project (`forge.InvalidRepositoryError`)."""
        host = host.lower()
        if not forge.dns_host(host) or not listed(host, hosts):
            raise forge.NotCoveredError("host_not_listed")
        if not valid_path(path):
            raise forge.InvalidRepositoryError(
                "the project's repository URL names no valid project"
            )
        self.host = host
        self.path = path
        self._token = token
        self._source = forge.source_of(token)
        self._project: dict[str, Any] | None = None

    def __repr__(self) -> str:  # never the token
        return f"GitLab({self.host!r}, {self.path!r})"

    def retry_at(self) -> datetime | None:
        """When the token's budget may be read again; None while it may now."""
        return forge.source_retry_at(self._source)

    # --- the one transport ------------------------------------------------------------------

    def _send(self, endpoint: str, query: dict[str, Any] | None = None) -> tuple[Any, Any] | None:
        """(the answer's JSON, its headers) of `GET https://{host}/api/v4{endpoint}`, or None
        for a 404."""
        held = forge.budget_take(self._source)
        if held is not None:
            raise forge.ForgeUnavailableError(
                "the forge's rate limit is spent until " + held.isoformat(),
                rate_limited=True,
                retry_at=held,
            )
        url = f"https://{self.host}{API}{endpoint}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        try:
            answer = outbound.read(
                url,
                cap=ANSWER_CAP,
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "PRIVATE-TOKEN": self._token,
                },
                host=self.host,
                redirects=0,
                operator_host=operator_host(self.host),
            )
        except outbound.Refused as refused:
            forge.budget_settled(self._source)
            if refused.reason == _MOVED:
                raise forge.NotCoveredError("repository_moved") from None
            raise forge.ForgeUnavailableError(
                f"the forge did not answer: {refused.reason}"
            ) from None
        headers = answer.headers
        limited = answer.status in (403, 429) and (
            headers.get("ratelimit-remaining") == "0" or "retry-after" in headers
        )
        forge.budget_note(
            self._source,
            limit=headers.get("ratelimit-limit"),
            remaining=headers.get("ratelimit-remaining"),
            reset=headers.get("ratelimit-reset"),
            retry_after=headers.get("retry-after"),
            spent=limited,
        )
        if answer.status == 404:
            return None
        if not 200 <= answer.status < 300:
            raise forge.ForgeUnavailableError(
                f"the forge answered {answer.status}" + (" (rate limit)" if limited else ""),
                answer.status,
                rate_limited=limited,
                retry_at=forge.source_retry_at(self._source) if limited else None,
            )
        try:
            return json.loads(answer.body), headers
        except ValueError:
            raise forge.ForgeUnavailableError("the forge's answer is no JSON") from None

    def _object(self, endpoint: str, query: dict[str, Any] | None = None) -> dict[str, Any] | None:
        found = self._send(endpoint, query)
        if found is None:
            return None
        if not isinstance(found[0], dict):
            raise forge.ForgeUnavailableError("the forge's answer has an unexpected shape")
        return found[0]

    def _page(
        self, endpoint: str, query: dict[str, Any], page: int
    ) -> tuple[list[dict[str, Any]], int | None] | None:
        """One page of a list and the number of the next, or None for a 404."""
        found = self._send(endpoint, {**query, "per_page": PAGE, "page": page})
        if found is None:
            return None
        items, headers = found
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise forge.ForgeUnavailableError("the forge's answer has an unexpected shape")
        following = headers.get("x-next-page") or ""
        return items, int(following) if following.isdigit() and int(following) > page else None

    # --- the project ------------------------------------------------------------------------

    def _in_project(self, rest: str) -> str:
        return f"/projects/{_quoted(self.path)}{rest}"

    def project(self) -> dict[str, Any]:
        """The project, read once per client. GitLab answers a moved project under its old
        path too, so a `path_with_namespace` other than the stored path (compared ignoring
        case) is `repository_moved`; a project the token cannot see is `no_grant`."""
        if self._project is None:
            found = self._object(self._in_project(""))
            if found is None:
                raise forge.NotCoveredError("no_grant")
            named = found.get("path_with_namespace")
            if not isinstance(named, str) or named.lower() != self.path.lower():
                raise forge.NotCoveredError("repository_moved")
            self._project = found
        return self._project

    def visibility(self) -> str | None:
        """`public`, `internal` or `private` as GitLab names it; None when it does not say."""
        value = self.project().get("visibility")
        return value if value in ("public", "internal", "private") else None

    def _read(self, rest: str, query: dict[str, Any] | None = None) -> dict[str, Any] | None:
        self.project()  # the moved check first: the reads below name the stored path
        return self._object(self._in_project(rest), query)

    # --- what the probe reads ---------------------------------------------------------------

    def merge_request(self, iid: int) -> dict[str, Any] | None:
        """The merge request with the iid `iid`, or None."""
        return self._read(f"/merge_requests/{int(iid)}")

    def commit(self, sha: str) -> dict[str, Any] | None:
        return self._read(f"/repository/commits/{_quoted(sha)}")

    def branch(self, name: str) -> dict[str, Any] | None:
        return self._read(f"/repository/branches/{_quoted(name)}")

    def tag(self, name: str) -> dict[str, Any] | None:
        return self._read(f"/repository/tags/{_quoted(name)}")

    def deployment(self, deployment_id: int) -> dict[str, Any] | None:
        return self._read(f"/deployments/{int(deployment_id)}")

    def statuses(self, sha: str) -> tuple[list[dict[str, Any]], bool]:
        """The commit statuses of `sha` (one per job and per external status), and whether
        they are all: past `MAX_PAGES` pages the rest is not read."""
        self.project()
        found: list[dict[str, Any]] = []
        page: int | None = 1
        while page is not None and page <= MAX_PAGES:
            answer = self._page(
                self._in_project(f"/repository/commits/{_quoted(sha)}/statuses"),
                {"all": "true"},
                page,
            )
            if answer is None:
                return found, True
            items, page = answer
            found.extend(items)
        return found, page is None

    def merged_requests(
        self, target: str, since: datetime, page: int = 1
    ) -> tuple[list[dict[str, Any]], int | None]:
        """One page of the merge requests merged into `target` and updated since `since`,
        oldest update first, and the next page's number."""
        self.project()
        answer = self._page(
            self._in_project("/merge_requests"),
            {
                "state": "merged",
                "target_branch": target,
                "updated_after": since.isoformat(),
                "order_by": "updated_at",
                "sort": "asc",
            },
            page,
        )
        return answer if answer is not None else ([], None)

    def token_self(self) -> dict[str, Any] | None:
        """What GitLab says about the token itself (its scopes, its expiry), for the check
        before it is stored; None when GitLab does not know it."""
        return self._object("/personal_access_tokens/self")
