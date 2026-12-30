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
- counts against the budget of that host and token (`budget_source`), which GitLab's
  `RateLimit-*` headers keep, by the same rules and shared with the other replicas as
  GitHub's; every 429 holds it;
- fails as `forge.ForgeUnavailableError` (the probe's `probe_unavailable`), never with
  GitLab's own text; a 404 is None.

GitLab answers a renamed or moved project under its old path too, without a redirect: so the
project is read first, and a `path_with_namespace` other than the stored one is
`repository_moved` (§11.4), as a redirect to `https` on the same host is on a project read.
Any other redirect is GitLab not answering. A ref or commit that cannot be one (empty, `.`,
`..`) is never sent. Known limits (§17.4.1): no path prefix
(`https://host/gitlab/…`) and no CA of the operator's.

The client reads; mapping GitLab's answers to the probe's fields is `gitlab_probe`'s.
What it reads of a project's token before `PUT …/forge/token` stores it is `read_token`'s
(`TokenRead`); judging that answer is the token store's (`forge_project_tokens.judge`).
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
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
# The values of `X-Next-Page` the hub takes for a number: ASCII digits, a few of them.
_PAGE_NUMBER = re.compile(r"[0-9]{1,6}")


class NoSuchRef(Exception):
    """A ref or a commit that cannot name one (empty, `.` or `..`): nothing is sent for it."""


class FileTooLarge(Exception):
    """A raw file GitLab answered with more bytes than the read's cap (`raw_file`): the file is
    there, and the hub does not read it (§17.3, a contract file over 1 MiB)."""


def listed(host: str, hosts: Iterable[tuple[str, str]]) -> bool:
    """Whether `host` is on the operator's read list with kind `gitlab` (§16.14)."""
    return any(name == host and kind == KIND for name, kind in hosts)


def operator_host(host: str) -> bool:
    """Whether a listed host may be read on a private, shared or unique local address: every
    listed host but `gitlab.com`, which never is, by default or listed by name (§17.4.1)."""
    return host.lower() != GITLAB_COM


def valid_path(path: str) -> bool:
    """A project's full path as the hub reads it: 2 to 22 segments, each a
    `forge.valid_segment` and none a bare `-`, which in GitLab begins a page's part of a URL
    (`/-/tree/…`), not a project's path."""
    segments = path.split("/")
    low, high = PATH_SEGMENTS
    return low <= len(segments) <= high and all(
        forge.valid_segment(s) and s != "-" for s in segments
    )


def _quoted(value: str) -> str:
    """One path parameter of the API, every reserved character encoded, `/` included. An
    empty value, `.` or `..` would name another resource (the list, or one a proxy or GitLab
    reaches by removing a dot segment), so none is sent (`NoSuchRef`)."""
    if value in ("", ".", ".."):
        raise NoSuchRef
    return urllib.parse.quote(value, safe="")


def _limited(status: int, headers: Any) -> bool:
    """Whether an answer says "later": every 429 (a proxy's throttle sends one without
    GitLab's headers too), and a 403 that says the budget is spent (`RateLimit-Remaining: 0`)
    or names a wait (a `Retry-After` with a value)."""
    if status == 429:
        return True
    if status != 403:
        return False
    remaining = (headers.get("ratelimit-remaining") or "").strip(" \t")
    return remaining == "0" or bool((headers.get("retry-after") or "").strip(" \t"))


def budget_source(host: str, token: str) -> str:
    """The budget of a GitLab token: per host and token, as 64 hex characters (as
    `forge_budget.source` holds), apart from any GitHub source (`forge.source_of` hashes a
    text that starts `token:`, `forge.app_source_of` one that starts `app:`)."""
    return hashlib.sha256(b"gitlab:" + host.encode() + b"\0" + token.encode()).hexdigest()


class GitLab:
    """Reads of one GitLab project, `path` on `host`, with the project's `token`."""

    def __init__(
        self,
        host: str,
        path: str | None,
        token: str,
        hosts: Iterable[tuple[str, str]],
        *,
        granted: Callable[[], str] | None = None,
    ) -> None:
        """`hosts` is the operator's read list (`config.forge_hosts`). A host that is not on
        it as `gitlab` is refused before anything is sent (`host_not_listed`), and so is a
        path that names no project (`forge.InvalidRepositoryError`) and an empty token
        (`no_grant`). The host is ASCII before it is compared: `lower()` folds some other
        characters into ASCII letters (the Kelvin sign into `k`).

        `granted`, when given, is asked right before every request for the token to send: the
        project's grant as it stands then (§17.4.1). It raises (`forge.NotCoveredError`) when
        there is none any more, and nothing is sent; a token other than the one held replaces
        it, with its own budget.

        `path` None makes a reader of no project: only the token's own reads (`token_self`,
        `user`), for the check of a forge write credential (§11.8, `read_credential`)."""
        if not host.isascii():
            raise forge.NotCoveredError("host_not_listed")
        host = host.lower()
        if not forge.dns_host(host) or not listed(host, hosts):
            raise forge.NotCoveredError("host_not_listed")
        if path is not None and not valid_path(path):
            raise forge.InvalidRepositoryError(
                "the project's repository URL names no valid project"
            )
        if not token.strip():
            raise forge.NotCoveredError("no_grant")
        self.host = host
        self.path = path
        self._token = token
        self._source = budget_source(host, token)
        self._granted = granted
        self._project: dict[str, Any] | None = None

    def __repr__(self) -> str:  # never the token
        return f"GitLab({self.host!r}, {self.path!r})"

    def retry_at(self) -> datetime | None:
        """When the token's budget may be read again; None while it may now."""
        return forge.source_retry_at(self._source)

    # --- the one transport ------------------------------------------------------------------

    def _send(
        self,
        endpoint: str,
        query: dict[str, Any] | None = None,
        *,
        project_read: bool = True,
        raw_cap: int | None = None,
    ) -> tuple[Any, Any] | None:
        """(the answer's JSON, its headers) of `GET https://{host}/api/v4{endpoint}`, or None
        for a 404. No redirect is followed. One to `https` on the same host, on a read of the
        project or below it (`project_read`), is the project moved (§11.4): `repository_moved`.
        Any other redirect (another host, scheme or port, no `Location`, or on a read that is
        no project's, such as a sign-in page in front of `/personal_access_tokens/self`) is
        GitLab not answering. With `raw_cap`, the body's bytes as they came instead of JSON,
        at most `raw_cap` of them: a successful answer with more is `FileTooLarge`."""
        url = f"https://{self.host}{API}{endpoint}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        if self._granted is not None:
            token = self._granted()  # the grant asked again, right before the request
            if not token.strip():
                raise forge.NotCoveredError("no_grant")
            if token != self._token:
                self._token, self._source = token, budget_source(self.host, token)
        held = forge.budget_take(self._source)
        if held is not None:
            raise forge.ForgeUnavailableError(
                "the forge's rate limit is spent until " + held.isoformat(),
                rate_limited=True,
                retry_at=held,
            )
        noted = False  # whether the answer's headers took the read out of flight
        try:
            try:
                answer = outbound.read(
                    url,
                    cap=ANSWER_CAP if raw_cap is None else raw_cap,
                    headers={
                        "Accept": "application/json" if raw_cap is None else "*/*",
                        "Accept-Encoding": "identity",
                        "PRIVATE-TOKEN": self._token,
                    },
                    host=self.host,
                    redirects=0,
                    operator_host=operator_host(self.host),
                )
            except outbound.Refused as refused:
                if refused.reason == "redirect_refused" and refused.same_host and project_read:
                    raise forge.NotCoveredError("repository_moved") from None
                if refused.answered is not None:
                    # The head came and the body was refused (too large, cut off): what the
                    # head said about the budget still counts, a rate limit above all.
                    status, said = refused.answered
                    limited = self._note(status, said)
                    noted = True
                    if limited:
                        raise self._refusal(status, limited) from None
                    if (
                        raw_cap is not None
                        and refused.reason == "too_large"
                        and 200 <= status < 300
                    ):
                        raise FileTooLarge from None  # the file is there, over the cap
                raise forge.ForgeUnavailableError(
                    f"the forge did not answer: {refused.reason}",
                    # The status its head gave, when one came and was no success: a 5xx stays
                    # the host's server error whatever became of its body. A 2xx whose body
                    # failed is a failed read, no refusal (status None, as GitHub's).
                    status=(
                        refused.answered[0]
                        if refused.answered is not None and not 200 <= refused.answered[0] < 300
                        else None
                    ),
                    # The host itself gave no whole answer (no connection, a timeout, an address
                    # refused, a body cut off after its head, as GitHub's `IncompleteRead`); a
                    # redirect, a body over the cap or one it cannot decode is this read's.
                    unanswered=not refused.undecodable
                    and (
                        refused.reason in ("timeout", "unavailable")
                        or (refused.answered is None and refused.reason != "redirect_refused")
                    ),
                ) from None
            headers = answer.headers
            limited = self._note(answer.status, headers)
            noted = True
        finally:
            if not noted:
                forge.budget_settled(self._source)
        if answer.status == 404:
            return None
        if not 200 <= answer.status < 300:
            raise self._refusal(answer.status, limited)
        if raw_cap is not None:
            return answer.body, headers
        try:
            return json.loads(answer.body), headers
        except ValueError:
            raise forge.ForgeUnavailableError("the forge's answer is no JSON") from None

    def _note(self, status: int, headers: Any) -> bool:
        """What an answer's head says about the budget, noted (the read is no longer in
        flight); whether it is a rate limit (`_limited`)."""
        limited = _limited(status, headers)
        forge.budget_note(
            self._source,
            limit=headers.get("ratelimit-limit"),
            remaining=headers.get("ratelimit-remaining"),
            reset=headers.get("ratelimit-reset"),
            retry_after=headers.get("retry-after"),
            spent=limited,
        )
        return limited

    def _refusal(self, status: int, limited: bool) -> forge.ForgeUnavailableError:
        return forge.ForgeUnavailableError(
            f"the forge answered {status}" + (" (rate limit)" if limited else ""),
            status,
            rate_limited=limited,
            retry_at=forge.source_retry_at(self._source) if limited else None,
        )

    def _object(
        self, endpoint: str, query: dict[str, Any] | None = None, *, project_read: bool = True
    ) -> dict[str, Any] | None:
        found = self._send(endpoint, query, project_read=project_read)
        if found is None:
            return None
        if not isinstance(found[0], dict):
            raise forge.ForgeUnavailableError("the forge's answer has an unexpected shape")
        return found[0]

    def _page(
        self, endpoint: str, query: dict[str, Any], page: int, *, project_read: bool = True
    ) -> tuple[list[dict[str, Any]], int | None] | None:
        """One page of a list and the number of the next (None on the last page), or None for
        a 404. Only an `X-Next-Page` that is present and empty ends a list; one that is
        missing, not a number or not the page after this one is no answer, so a page that
        repeats, skips or goes back never passes for a complete list. The header's text is
        never in the error."""
        if page < 1:
            raise ValueError("a page is numbered from 1")
        found = self._send(
            endpoint, {**query, "per_page": PAGE, "page": page}, project_read=project_read
        )
        if found is None:
            return None
        items, headers = found
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise forge.ForgeUnavailableError("the forge's answer has an unexpected shape")
        following = headers.get("x-next-page")
        if following is None or not following.isascii():
            # Missing, or with a character outside ASCII: a non-ASCII space must neither end
            # a list nor pad a number, so nothing is stripped before this test.
            raise forge.ForgeUnavailableError("the forge's list names no next page it can have")
        text = following.strip(" \t")  # HTTP's own white space only
        if text == "":
            return items, None
        if not _PAGE_NUMBER.fullmatch(text) or int(text) != page + 1:
            raise forge.ForgeUnavailableError("the forge's list names no next page it can have")
        return items, page + 1

    # --- the project ------------------------------------------------------------------------

    def _project_path(self) -> str:
        """The project's full path; a reader of no project reads no project."""
        if self.path is None:
            raise ValueError("this reader names no project")
        return self.path

    def _in_project(self, rest: str) -> str:
        return f"/projects/{_quoted(self._project_path())}{rest}"

    def project(self) -> dict[str, Any]:
        """The project, read once per client. GitLab answers a moved project under its old
        path too, so a `path_with_namespace` other than the stored path (compared ignoring
        case) is `repository_moved`; a project the token cannot see is `no_grant`."""
        if self._project is None:
            found = self._object(self._in_project(""))
            if found is None:
                raise forge.NotCoveredError("no_grant")
            named = found.get("path_with_namespace")
            if (
                not isinstance(named, str)
                or not named.isascii()  # `lower()` folds some other characters into ASCII
                or named.lower() != self._project_path().lower()
            ):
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

    def _ref_read(self, kind: str, name: str) -> dict[str, Any] | None:
        """A commit, branch or tag by `name`; None when GitLab has none, and for a name that
        cannot be one (`NoSuchRef`), with nothing sent."""
        try:
            rest = f"/repository/{kind}/{_quoted(name)}"
        except NoSuchRef:
            return None
        return self._read(rest)

    def commit(self, sha: str) -> dict[str, Any] | None:
        return self._ref_read("commits", sha)

    def branch(self, name: str) -> dict[str, Any] | None:
        return self._ref_read("branches", name)

    def tag(self, name: str) -> dict[str, Any] | None:
        return self._ref_read("tags", name)

    def source_project(self, project_id: int) -> dict[str, Any] | None:
        """Another project on the same host by its numeric id: the project a fork's merge
        request comes from (§17.4.1 `head_repo`). None when GitLab has none or the token cannot
        see it: a 404, and a 403 that is no rate limit (GitLab refuses a project the token has
        no access to either way). No read of the stored project's own path: a redirect here is
        GitLab not answering, never a moved project."""
        self.project()  # the moved check first, as every read below the project
        try:
            return self._object(f"/projects/{int(project_id)}", project_read=False)
        except forge.NotCoveredError:
            raise
        except forge.ForgeUnavailableError as error:
            if error.status == 403 and not error.rate_limited:
                return None
            raise

    def deployment(self, deployment_id: int) -> dict[str, Any] | None:
        return self._read(f"/deployments/{int(deployment_id)}")

    def statuses(
        self, sha: str, project_id: int | None = None
    ) -> tuple[list[dict[str, Any]], bool]:
        """The latest commit status of `sha` for each job and each external status (GitLab's
        default without `all`: a retried job counts by its last run, not by the failed one
        before it), and whether they are all: past `MAX_PAGES` pages the rest is not read.
        A commit GitLab does not know has none, and so has a name that cannot be one (nothing
        is sent); a 404 after the first page is no answer. With `project_id`, the statuses in
        that project of the same host (a fork's, where its merge request's head runs), read
        by its id: a redirect there is GitLab not answering, never the project moved."""
        try:
            rest = f"/repository/commits/{_quoted(sha)}/statuses"
        except NoSuchRef:
            return [], True
        own = project_id is None
        endpoint = self._in_project(rest) if own else f"/projects/{int(project_id or 0)}{rest}"
        self.project()
        found: list[dict[str, Any]] = []
        page: int | None = 1
        while page is not None and page <= MAX_PAGES:
            answer = self._page(endpoint, {}, page, project_read=own)
            if answer is None:
                if page > 1:
                    raise forge.ForgeUnavailableError("the forge's list ended without a last page")
                return found, True
            items, page = answer
            found.extend(items)
        return found, page is None

    def merged_requests(
        self, target: str, since: datetime, page: int = 1
    ) -> tuple[list[dict[str, Any]], int | None]:
        """One page of the merge requests merged into `target` and updated since `since`,
        newest update first, and the next page's number. `since` must name its zone (sent in
        UTC, so a GitLab in another zone reads the same moment); `page` counts from 1. A 404
        on any page is no answer (`forge.ForgeUnavailableError`), never an empty list.

        Newest first, as the GitHub scan reads (`forge.Forge.merged_pulls`): a merge request
        updated while a scan pages on moves to the front, so the pages behind it shift back
        and one is read twice (the dedupe key keeps it one item), never skipped. Oldest first,
        a move to the end would shift a merge request not yet read onto a page already read."""
        if since.tzinfo is None or since.utcoffset() is None:
            raise ValueError("since must be a time with a zone")
        if page < 1:
            raise ValueError("a page is numbered from 1")
        self.project()
        answer = self._page(
            self._in_project("/merge_requests"),
            {
                "state": "merged",
                "target_branch": target,
                "updated_after": since.astimezone(UTC).isoformat(),
                "order_by": "updated_at",
                "sort": "desc",
            },
            page,
        )
        if answer is None:
            # Not an empty list: the project answered, its list of merge requests did not. Taken
            # as an empty last page, the scan's cursor would move past merges it never saw.
            raise forge.ForgeUnavailableError("the forge gave no list of merge requests")
        return answer

    def merge_request_diffs(
        self, iid: int, page: int = 1
    ) -> tuple[list[dict[str, Any]], int | None] | None:
        """One page of a merge request's changed files with their diffs, in GitLab's order,
        and the next page's number; None when GitLab has no such merge request (or no list of
        its diffs, an older GitLab). A 404 after the first page is no answer."""
        self.project()
        answer = self._page(self._in_project(f"/merge_requests/{int(iid)}/diffs"), {}, page)
        if answer is None and page > 1:
            raise forge.ForgeUnavailableError("the forge's list ended without a last page")
        return answer

    def raw_file(self, path: str, ref: str, cap: int) -> bytes | None:
        """The file at `path` in the commit `ref`, its bytes as stored; None when GitLab has
        none there, or for a path or ref that cannot name one (nothing is sent). More than
        `cap` bytes is `FileTooLarge`."""
        try:
            rest = f"/repository/files/{_quoted(path)}/raw"
            _quoted(ref)
        except NoSuchRef:
            return None
        self.project()  # the moved check first, as every read below the project
        found = self._send(self._in_project(rest), {"ref": ref}, raw_cap=cap)
        if found is None:
            return None
        body: bytes = found[0]
        return body

    def token_self(self) -> dict[str, Any] | None:
        """What GitLab says about the token itself (its scopes, its expiry), for the check
        before it is stored; None when GitLab does not know it. No project read: a redirect
        here (a sign-in page, a path prefix) is GitLab not answering, never a moved project."""
        return self._object("/personal_access_tokens/self", project_read=False)

    def user(self) -> dict[str, Any] | None:
        """Whose token it is (`GET /user`): a project or group access token's bot, or a
        person; None when GitLab does not know it. No project read, as `token_self`."""
        return self._object("/user", project_read=False)


# --- the check of a project's token before it is stored (§17.4.1) --------------------------

# The bot GitLab creates for a project or group access token is named by that project's or
# group's id: `project_{id}_bot_{hex}`, or, on GitLab before 14.x, `project_{id}_bot` with an
# optional number. Only a user GitLab marks `bot: true` is read by its name at all.
_BOT = re.compile(r"(project|group)_([1-9][0-9]{0,17})_bot(?:_[0-9a-f]{1,64}|[0-9]{0,6})")


@dataclass(frozen=True)
class TokenRead:
    """What GitLab says of a token presented for one project. Every field is GitLab's own
    answer, read as data: the store judges it (`forge_project_tokens.judge`), and never
    forwards a string of it but the scopes of an accepted token."""

    # The token's scopes as GitLab lists them.
    scopes: tuple[str, ...]
    # Its expiry date; None for a token that does not expire.
    expires_at: date | None
    # False for a revoked or expired token GitLab still describes.
    active: bool
    # Whose token it is: `project` (a project access token), `group` (a group access
    # token) or `personal`; anything else (`other`) is no project access token.
    kind: str
    # For a project access token, the id of the project it belongs to; else None.
    token_project_id: int | None
    # The id of the project at the checked path, as GitLab answers it to this token.
    project_id: int | None
    # The token's numeric access level in that project (GitLab's 10 Guest, 20 Reporter,
    # ...); None when GitLab names none.
    access_level: int | None


class TokenRefusedError(Exception):
    """GitLab answered, and refused the token: a 401, a 403 that is no rate limit, or a 404
    on the token's own reads or on the project. A wrong, revoked or expired token, one
    without a scope that reads the API, or one with no access to the project."""


def _shape() -> forge.ForgeUnavailableError:
    return forge.ForgeUnavailableError("the forge's answer has an unexpected shape")


def _number(value: Any) -> int | None:
    """A JSON integer GitLab sent, never a boolean (`True` is an `int` in Python)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _scopes(own: dict[str, Any]) -> tuple[str, ...]:
    scopes = own.get("scopes")
    if not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes):
        raise _shape()
    return tuple(scopes)


def _expiry(own: dict[str, Any]) -> date | None:
    """`expires_at` as GitLab sends it: present, and either `YYYY-MM-DD` or an explicit null
    for a token that never expires. A missing key is no answer, never "does not expire": the
    store would record a never-expiring token from an answer that said nothing."""
    if "expires_at" not in own:
        raise _shape()
    value = own["expires_at"]
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise _shape()
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise _shape() from None


def _active(own: dict[str, Any]) -> bool:
    """Whether the token is active: `active` and `revoked` must both be present as JSON
    booleans, or the answer is no answer. Only `active: true` with `revoked: false` is active;
    a missing, null or textual flag never lets a token pass as one."""
    active, revoked = own.get("active"), own.get("revoked")
    if not isinstance(active, bool) or not isinstance(revoked, bool):
        raise _shape()
    return active and not revoked


def _same_user(own: dict[str, Any], user: dict[str, Any]) -> None:
    """The token's `user_id` and `/user`'s `id` are both JSON integers and the same: two
    reads with one token that name two users are no answer the hub can judge."""
    token_user, user_id = _number(own.get("user_id")), _number(user.get("id"))
    if token_user is None or user_id is None or token_user != user_id:
        raise _shape()


def _owner(user: dict[str, Any]) -> tuple[str, int | None]:
    """The kind of token by its user, and for a project access token the project's id."""
    if user.get("bot") is not True:
        return ("personal" if user.get("bot") is False else "other"), None
    username = user.get("username")
    found = _BOT.fullmatch(username) if isinstance(username, str) else None
    if found is None:
        return "other", None
    kind, number = found.group(1), int(found.group(2))
    return kind, (number if kind == "project" else None)


def _access_level(project: dict[str, Any]) -> int | None:
    """The token's level in the project: the higher of its own membership's and its group's,
    as GitLab names them under `permissions`; None when it names neither."""
    permissions = project.get("permissions")
    if not isinstance(permissions, dict):
        return None
    levels = [
        level
        for name in ("project_access", "group_access")
        if isinstance(access := permissions.get(name), dict)
        and (level := _number(access.get("access_level"))) is not None
    ]
    return max(levels) if levels else None


def read_token(host: str, path: str, token: str, hosts: Iterable[tuple[str, str]]) -> TokenRead:
    """Ask `https://{host}/api/v4` about `token` for the project at `path`, with the token and
    nowhere else (§17.4.1): the token itself (`/personal_access_tokens/self`: scopes, expiry,
    whether it is active), whose it is (`/user`: a project access token's bot names its
    project) and the project (`/projects/{path}`: its id and the token's access level there).

    `TokenRefusedError` when GitLab refuses the token; `forge.NotCoveredError`
    (`repository_moved`) when GitLab answers the project under another path;
    `forge.ForgeUnavailableError` when GitLab does not answer, is rate limited, or answers in
    a shape the hub does not read: the token's own answer without `expires_at`, without
    boolean `active` and `revoked`, or naming another user than `/user` does."""
    reader = GitLab(host, path, token, hosts)
    try:
        own = reader.token_self()
        if own is None:
            raise TokenRefusedError
        scopes, expires_at, active = _scopes(own), _expiry(own), _active(own)
        user = reader.user()
        if user is None:
            raise TokenRefusedError
        _same_user(own, user)
        project = reader.project()
    except forge.NotCoveredError as refused:
        if refused.reason == "no_grant":  # the token does not see the project at all
            raise TokenRefusedError from None
        raise
    except forge.ForgeUnavailableError as failed:
        if failed.status in (401, 403) and not failed.rate_limited:
            raise TokenRefusedError from None
        raise
    kind, token_project_id = _owner(user)
    return TokenRead(
        scopes=scopes,
        expires_at=expires_at,
        active=active,
        kind=kind,
        token_project_id=token_project_id,
        project_id=_number(project.get("id")),
        access_level=_access_level(project),
    )


# --- the check of a forge write credential before it is stored (§11.8) ----------------------


@dataclass(frozen=True)
class CredentialRead:
    """What GitLab says of a forge write credential's token: its own reads, no project's.
    Every field is GitLab's answer, read as data; the credential store keeps them for the
    owner to read (`forge_credentials`)."""

    scopes: tuple[str, ...]
    expires_at: date | None
    active: bool  # False for a revoked or expired token GitLab still describes
    kind: str  # `personal`, `project`, `group` or `other`, by the token's user (`_owner`)
    login: str  # the token's user's `username`


def read_credential(host: str, token: str, hosts: Iterable[tuple[str, str]]) -> CredentialRead:
    """Ask `https://{host}/api/v4` about a write credential's `token`, with the token and
    nowhere else (§11.8): `/personal_access_tokens/self` (scopes, expiry, whether it is active)
    and `/user` (whose it is), the two reads `read_token` makes before the project's.

    `TokenRefusedError` when GitLab refuses the token (a 401, a 403 that is no rate limit, a
    404 on either read); `forge.ForgeUnavailableError` when it does not answer, is rate
    limited, or answers in a shape the hub does not read, a user without a `username`
    included."""
    reader = GitLab(host, None, token, hosts)
    try:
        own = reader.token_self()
        if own is None:
            raise TokenRefusedError
        scopes, expires_at, active = _scopes(own), _expiry(own), _active(own)
        user = reader.user()
        if user is None:
            raise TokenRefusedError
        _same_user(own, user)
    except forge.ForgeUnavailableError as failed:
        if failed.status in (401, 403) and not failed.rate_limited:
            raise TokenRefusedError from None
        raise
    login = user.get("username")
    if not isinstance(login, str) or not login:
        raise _shape()
    kind, _ = _owner(user)
    return CredentialRead(
        scopes=scopes, expires_at=expires_at, active=active, kind=kind, login=login
    )
