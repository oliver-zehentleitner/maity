"""The probe's reads of a GitLab project, in §11's shapes (docs/api.md §17.4.1).

A GitLab project is read with its project access token alone (`forge_project_tokens.grant`),
through the GitLab client (`gitlab.GitLab`, §11.1's transport rule). `Reader` is what the
project's source choice (`forge_access`) hands the probe; it maps GitLab's answers to the
probe's fields:

- a merge request (`?pr=`, by its iid) with the mapping table of §17.4.1: `state`, `draft`,
  `head_sha`, `head_ref`, `head_repo` (the source project's full path, a fork's own included),
  `base` (the target branch), `mergeable`, `merged_at`, `merge_sha` and `card_ids`;
- a branch, a tag (the commit it points to) and a commit with its statuses;
- the head's commit statuses as `checks` and `checks_detail` (`checks`), from which
  `required_check` is read as on GitHub (`forge.required_check`);
- the visibility: only `public` counts as public (§16.9, `merge.public`);
- for the ticker (§17.4, §17.4.1 "The merge scan"): the merge requests merged into the default
  branch, their changed files with diffs, a file at a commit and a deployment, under the
  names and in the shapes of `forge.Forge`'s (`merged_pulls`, `pull_files`, `file_at`,
  `deployment`), so `probe.announce_merges` and `announce_deploy` read either forge alike.

The grant is asked again, on the project's current row, right before every request to GitLab
(`Reader._granted`, handed to the client): whatever decided the source earlier (the choice,
kept for minutes, or a webhook's intake) is never what a read relies on. A token GitLab
refuses (401) is recorded `rejected` for the very token that was sent
(`forge_project_tokens.checked_again`), and the read answers `token_rejected`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypeVar

from sqlalchemy import Engine, select

from maity_hub import forge, forge_access, forge_project_tokens, gitlab, write_guard
from maity_hub import tables as t
from maity_hub.events import lock_project, transaction

T = TypeVar("T")

# A merge request's `state` (§17.4.1); anything else is an answer of an unexpected shape.
STATES = {"opened": "open", "locked": "open", "merged": "merged", "closed": "closed"}
# Kept only in the stored observation, never in an answer (`probe.Observation.shown`): the
# merge request comes from another project than the project's own, whether or not that
# project's path could be read. `head_repo` alone cannot say so when it is null.
FORK = "_fork"
# The most pages of a merge request's diffs one read asks for (`Reader.pull_files`).
DIFF_PAGES = gitlab.MAX_PAGES
# A merge request's `changes_count` that is an exact number: ASCII digits alone, never GitLab's
# `N+` for a count over its limit.
_DIGITS = re.compile(r"[0-9]{1,9}")


# --- the head's commit statuses ----------------------------------------------------------


def _blocking(item: dict[str, Any]) -> bool:
    """A manual job GitLab marks as not allowed to fail ("manual, blocking")."""
    return item.get("allow_failure") is False


def detail_status(item: dict[str, Any]) -> str:
    """One status as `checks_detail` and `required_check` read it (§17.4.1): `failed` is
    `success` for a job with `allow_failure`; `canceled` is `cancelled`; a job still to run,
    a manual one of either kind included, is `pending`; `skipped` stays `skipped`. A status
    GitLab may add later is `pending`: it has not passed."""
    status = item.get("status")
    if status == "success":
        return "success"
    if status == "failed":
        return "success" if item.get("allow_failure") is True else "failure"
    if status == "canceled":
        return "cancelled"
    if status == "skipped":
        return "skipped"
    return "pending"


def summary(items: Iterable[dict[str, Any]]) -> str:
    """`checks`, GitLab's own pipeline verdict from the raw statuses, not from `checks_detail`
    (§17.4.1): `failure` when a job failed that may not or was cancelled; else `pending` while
    one is still to run, a blocking manual job included; else `success` when at least one job
    counts. A skipped job and an optional manual job count for nothing, so a head with only
    such jobs, or with none, is `none`."""
    failed = waiting = counted = False
    for item in items:
        status = item.get("status")
        if status == "canceled" or (status == "failed" and item.get("allow_failure") is not True):
            failed = True
        elif status == "manual":
            waiting = waiting or _blocking(item)
        elif status in ("success", "failed"):
            counted = True  # a failed job with `allow_failure` counts as passed
        elif status != "skipped":
            waiting = True  # still to run, or a status GitLab may add later
    if failed:
        return "failure"
    if waiting:
        return "pending"
    return "success" if counted else "none"


def checks(statuses: list[dict[str, Any]], complete: bool) -> tuple[str, list[dict[str, str]]]:
    """`(checks, checks_detail)` of a head: one entry per job and per external status, by its
    `name`. Statuses past the client's last page leave the sum `unknown`, as on GitHub: never
    `none` or `missing` from a partial read (§11.4)."""
    detail = []
    for item in statuses:
        name = item.get("name")
        if not isinstance(name, str):
            raise forge.ForgeUnavailableError("the forge's answer has an unexpected shape")
        detail.append({"name": name, "status": detail_status(item)})
    if not complete:
        return "unknown", detail
    return summary(statuses), detail


# --- a merge request ---------------------------------------------------------------------


def mergeable(mr: dict[str, Any]) -> str:
    """GitLab's merge status (§17.4.1): mergeable is `mergeable`, a conflict `conflicting`,
    anything else (checking, unchecked, a discussion open, a pipeline to pass) `unknown`. The
    detailed status where GitLab gives one, its older `merge_status` otherwise."""
    detailed = mr.get("detailed_merge_status")
    if detailed == "conflict" or mr.get("has_conflicts") is True:
        return "conflicting"
    if detailed is not None:
        return "mergeable" if detailed == "mergeable" else "unknown"
    return "mergeable" if mr.get("merge_status") == "can_be_merged" else "unknown"


def merge_sha(mr: dict[str, Any]) -> str | None:
    """`merge_commit_sha`, else `squash_commit_sha`, else (a fast-forward merge) `sha`."""
    for key in ("merge_commit_sha", "squash_commit_sha", "sha"):
        value = mr.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _sha(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise forge.ForgeUnavailableError("the forge's answer has an unexpected shape")
    return value


def _integer(value: Any) -> bool:
    """A JSON integer GitLab sent, never a boolean (`True` is an `int` in Python)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _changed(item: dict[str, Any]) -> dict[str, Any] | None:
    """One file of a merge request's diffs as `{path, previous, patch}`; None for an entry that
    names no path. `previous` is the old path of a rename. `patch` is GitLab's diff, null when
    GitLab sends none: marked too large or collapsed, or empty (a binary file, a diff GitLab
    left out), so the sections of a contract file are then unknown (§17.3)."""
    path = item.get("new_path")
    if not isinstance(path, str) or not path:
        return None
    old = item.get("old_path")
    renamed = (
        item.get("renamed_file") is True and isinstance(old, str) and bool(old) and old != path
    )
    diff = item.get("diff")
    withheld = item.get("too_large") is True or item.get("collapsed") is True
    return {
        "path": path,
        "previous": old if renamed else None,
        "patch": diff if isinstance(diff, str) and diff and not withheld else None,
    }


@dataclass(frozen=True)
class _Head:
    """A merge request's head: `head_repo`, whether it is a fork, the project its statuses
    are read in (None: the project's own), and whether the token sees that project."""

    path: str | None
    fork: bool
    project_id: int | None
    seen: bool


class _Use:
    """The grant one read sent: the token a 401 marks `rejected` is that one, no later one."""

    grant: forge_project_tokens.Grant | None = None


class Reader:
    """The probe's reads of one GitLab project. Kept with the project's source choice, so it
    holds no token: every read asks the grant again, and every request inside it too."""

    def __init__(
        self,
        engine: Engine,
        key: bytes | None,
        project_id: str,
        url: str,
        hosts: tuple[tuple[str, str], ...],
    ) -> None:
        self.engine = engine
        self.key = key
        self.project_id = project_id
        self.url = url  # the repository URL the source was chosen for, as stored
        self.hosts = hosts
        found = forge_project_tokens.target(url)
        self.host, self.path = found if found is not None else ("", "")
        # The diff base the last `pull_files` read with its count: (iid, base_sha).
        self._base: tuple[int, str | None] | None = None

    def __repr__(self) -> str:  # never a token
        return f"gitlab_probe.Reader({self.project_id!r}, {self.url!r})"

    # --- the grant, asked again before every request ---------------------------------------

    def _granted(self, use: _Use) -> str:
        """The project's token as its current row stands, right before a request: `no_grant`
        when the row moved to another repository or is gone, else `grant()`'s own refusal
        (`no_grant`, `token_rejected`). Plain reads, no lock; no connection is held once it
        answers."""
        with self.engine.connect() as conn:
            project = conn.execute(
                select(t.project).where(t.project.c.id == self.project_id)
            ).first()
            if project is None or project.repository_url != self.url:
                raise forge.NotCoveredError("no_grant")
            try:
                grant = forge_project_tokens.grant(conn, self.key, project)
            except forge_project_tokens.NoGrant as refused:
                raise forge.NotCoveredError(refused.reason) from None
        use.grant = grant
        return grant.token

    def _read(self, read: Callable[[gitlab.GitLab], T]) -> T:
        """One read with a client of its own (the project read once, for this read only), the
        grant asked before each of its requests. A 401 marks the token sent `rejected` and
        answers `token_rejected`; an answer of an unexpected shape is GitLab not answering."""
        if not self.path:
            raise forge.InvalidRepositoryError("the project's repository URL names no project")
        use = _Use()
        try:
            client = gitlab.GitLab(
                self.host,
                self.path,
                self._granted(use),
                self.hosts,
                granted=lambda: self._granted(use),
            )
            return read(client)
        except forge.NotCoveredError:
            raise
        except forge.ForgeUnavailableError as error:
            if error.status == 401 and not error.rate_limited and use.grant is not None:
                self._rejected(use.grant)
                raise forge.NotCoveredError("token_rejected") from None
            raise
        except (KeyError, TypeError, AttributeError, ValueError) as error:
            raise forge.ForgeUnavailableError(
                f"the forge answered in an unexpected shape: {type(error).__name__}"
            ) from None

    def _rejected(self, used: forge_project_tokens.Grant) -> None:
        """GitLab refused the token that was sent: `rejected` until the owner sets one again,
        only while that very token is stored (its `generation`). The project has no source from
        that write on: `probe_via` and `probe_configured` say so at once, stored and in this
        process, not only after the next choice."""
        with transaction(self.engine) as conn:
            # The hub's own record of GitLab's answer, not the caller's write: it commits
            # whatever happened to the calling account or bridge meanwhile (as
            # `ForgeAccess._note_via` and `_gone` do), so the rejection is never lost.
            write_guard.exempt(conn)
            lock_project(conn, self.project_id)  # `note_via` writes the project's row
            if forge_project_tokens.checked_again(conn, self.project_id, used, None):
                forge_access.note_via(conn, self.project_id, None)

    # --- what the probe reads (the names and arguments of `forge.Forge`'s reads) ----------

    def _checks(
        self, client: gitlab.GitLab, sha: str, project_id: int | None = None
    ) -> tuple[str, list[dict[str, str]]]:
        """The head's statuses where the head is: the project's own, or with `project_id` a
        fork's (§17.4.1, "the head's commit statuses")."""
        try:
            statuses, complete = client.statuses(sha, project_id)
        except forge.NotCoveredError:
            raise
        except forge.ForgeUnavailableError as error:
            if error.status == 403 and not error.rate_limited:  # no permission on the jobs
                return "unknown", []
            raise
        return checks(statuses, complete)

    def _head(self, client: gitlab.GitLab, mr: dict[str, Any]) -> _Head:
        """Where the merge request's head is. The project itself when the source project is
        the project (or GitLab names none: the head is then read where the merge request is);
        a fork's own path read by its id, its statuses read there; a fork the token cannot see
        (a 404 or a 403) has `head_repo` null and its statuses unread (`unknown`)."""
        source = mr.get("source_project_id")
        if not isinstance(source, int) or isinstance(source, bool):
            return _Head(None, False, None, True)
        own = client.project()
        if source == own.get("id"):
            return _Head(_text(own.get("path_with_namespace")), False, None, True)
        found = client.source_project(source)
        if found is None:
            return _Head(None, True, source, False)
        return _Head(_text(found.get("path_with_namespace")), True, source, True)

    def pull_request(self, repository: str, number: int) -> dict[str, Any]:
        """The merge request with the iid `number`, as §11's `pr`; `{number, found: false}` when
        the project has none."""
        del repository  # always the project's own path

        def read(client: gitlab.GitLab) -> dict[str, Any]:
            mr = client.merge_request(number)
            if mr is None:
                return {"number": number, "found": False}
            state = STATES.get(mr.get("state"))  # type: ignore[arg-type]
            if state is None:
                raise forge.ForgeUnavailableError("the forge's answer has an unexpected shape")
            merged = state == "merged"
            head_sha = _sha(mr.get("sha"))
            head = self._head(client, mr)
            # A fork's pipeline runs in the fork: its statuses are read there, by its id. One
            # the token cannot see says nothing of its checks: `unknown`, never `none`.
            summed, detail = (
                self._checks(client, head_sha, head.project_id) if head.seen else ("unknown", [])
            )
            head_repo, fork = head.path, head.fork
            title = _text(mr.get("title"))
            return {
                "number": number,
                "found": True,
                # Built from the stored URL as creation stores one (a row stored before URLs
                # were normalised included), as the ticker's `url` is (§17.4.1): no link of
                # GitLab's own reaches an answer.
                "url": f"https://{self.host}/{self.path}/-/merge_requests/{number}",
                "title": title,
                "state": state,
                "draft": mr.get("draft") is True,
                "head_sha": head_sha,
                "head_ref": _text(mr.get("source_branch")),
                "head_repo": head_repo,
                "card_ids": forge.card_ids(mr.get("title"), mr.get("description")),
                "base": _text(mr.get("target_branch")),
                "mergeable": None if merged else mergeable(mr),
                "checks": summed,
                "checks_detail": detail,
                "merged_at": _text(mr.get("merged_at")) if merged else None,
                "merge_sha": merge_sha(mr) if merged else None,
                FORK: fork,
            }

        return self._read(read)

    def branch(self, repository: str, name: str) -> dict[str, Any]:
        del repository

        def read(client: gitlab.GitLab) -> dict[str, Any]:
            found = client.branch(name)
            if found is None:
                return {"name": name, "head_sha": None, "found": False}
            return {"name": name, "head_sha": _sha(found["commit"]["id"]), "found": True}

        return self._read(read)

    def tag(self, repository: str, name: str) -> dict[str, Any]:
        """The commit the tag points to, an annotated tag's too (GitLab's `commit.id`)."""
        del repository

        def read(client: gitlab.GitLab) -> dict[str, Any]:
            found = client.tag(name)
            if found is None:
                return {"name": name, "sha": None, "found": False}
            return {"name": name, "sha": _sha(found["commit"]["id"]), "found": True}

        return self._read(read)

    def commit(self, repository: str, sha: str) -> dict[str, Any]:
        """`{sha, found, checks, checks_detail}`, `{sha, found: false}` when GitLab does not
        have it (§11 `?commit=`, §6.13)."""
        del repository

        def read(client: gitlab.GitLab) -> dict[str, Any]:
            if client.commit(sha) is None:
                return {"sha": sha, "found": False}
            summed, detail = self._checks(client, sha)
            return {"sha": sha, "found": True, "checks": summed, "checks_detail": detail}

        return self._read(read)

    # --- the merge scan and the deploy read (§17.4, §17.4.1) -------------------------------

    def _merged(
        self, mr: dict[str, Any], own_id: Any, public: bool, floor: datetime
    ) -> dict[str, Any] | None:
        """One merged merge request in the shape of `forge.Forge.merged_pulls`, or None when it
        was merged before `floor` or GitLab names no merge time. `head` is its source branch
        only when that branch is the project's own: a fork's branch of the same name is
        another branch, and links no card by a checkpoint (§17.3)."""
        iid = mr.get("iid")
        if not isinstance(iid, int) or isinstance(iid, bool) or iid < 1:
            raise forge.ForgeUnavailableError("the forge's answer has an unexpected shape")
        merged_at = _text(mr.get("merged_at"))
        moment = forge.moment(merged_at)
        if merged_at is None or moment is None or moment < floor:
            return None
        source = mr.get("source_project_id")
        # Both JSON integers: `True == 1` in Python, so an `id: true` would pass for project 1.
        own = _integer(source) and _integer(own_id) and source == own_id
        author = mr.get("author")
        return {
            "number": iid,
            "title": _text(mr.get("title")) or "",
            # Built from the stored URL, as `pull_request`'s (§17.4.1 `url`).
            "url": f"https://{self.host}/{self.path}/-/merge_requests/{iid}",
            "merge_sha": merge_sha(mr),
            "base": _text(mr.get("target_branch")),
            "base_sha": None,  # not in GitLab's list: `merge_base` reads it where it is needed
            "head": _text(mr.get("source_branch")) if own else None,
            "merged_at": merged_at,
            "author": _text(author.get("username")) if isinstance(author, dict) else None,
            "public": public,
        }

    def merged_pulls(
        self,
        repository: str,
        base: str,
        since: datetime,
        start: int = 1,
        pages: int = 20,
        merged_after: datetime | None = None,
    ) -> tuple[list[dict[str, Any]], int | None]:
        """The merge requests merged into `base` and updated since `since`, merged at or after
        `merged_after` (default `since`), newest update first from page `start`, at most
        `pages` pages of 100, as `forge.Forge.merged_pulls` answers: the second value is the
        page to go on from when that bound cut the scan, else None. Both bounds are taken to
        their whole second, so an update or merge in the bound's own second is read again
        rather than lost. `public` is the visibility this read's project answer names: only
        GitLab's `public` (§17.4.1 "Visibility"), anything else and no answer false."""
        del repository
        floor = (merged_after if merged_after is not None else since).replace(microsecond=0)
        bound = since.replace(microsecond=0)

        def read(client: gitlab.GitLab) -> tuple[list[dict[str, Any]], int | None]:
            found: list[dict[str, Any]] = []
            page = start
            for _ in range(pages):
                items, following = client.merged_requests(base, bound, page)
                own_id, public = client.project().get("id"), client.visibility() == "public"
                for mr in items:
                    entry = self._merged(mr, own_id, public, floor)
                    if entry is not None:
                        found.append(entry)
                if following is None:
                    return found, None
                page = following
            return found, page

        return self._read(read)

    def pull_files(
        self, repository: str, number: int, cap: int = 300
    ) -> tuple[list[dict[str, Any]], bool]:
        """The changed files of the merge request `number` in GitLab's order, at most `cap`,
        each `{path, previous, patch}` as `forge.Forge.pull_files` answers them, and whether
        the list is incomplete: over the cap, a list GitLab does not give, or an entry without
        its path (§17.3: a merge the hub cannot see in full reaches more members). `patch` is
        null when GitLab sends no diff for the file (too large, collapsed, or empty).

        The read is bounded whatever GitLab answers: every entry counts toward `cap`, a path or
        not; an empty page that names a next one ends it; and at most `gitlab.MAX_PAGES` pages
        are asked for (`DIFF_PAGES`). Each of these ends it as incomplete. Ten pages read all
        300 paths at any page size of 30 or more (GitLab's own is the 100 asked for), so a proxy
        that cuts pages short is still read in full down to that size, and below it the merge
        reaches more members, never fewer.

        A list that ends below the cap is complete only when the merge request says so: GitLab
        cuts the list of diffs short at the instance's diff limits (which an admin may set below
        300) and the pages then simply end. So the merge request itself is read (one request,
        only for a list that ended within the cap), and its `changes_count`, the number of
        changed files GitLab counted, must be digits alone equal to the entries seen. Missing,
        not a number, `N+` (GitLab's form for a count over its limit) or another number is
        incomplete. That read's diff base is kept for `merge_base`, so a merge that touches
        the contract costs no second read of it."""
        del repository

        def read(client: gitlab.GitLab) -> tuple[list[dict[str, Any]], bool]:
            files: list[dict[str, Any]] = []
            seen = 0  # every entry GitLab returned, a path or not
            incomplete = False
            page = 1
            for _ in range(DIFF_PAGES):
                answer = client.merge_request_diffs(number, page)
                if answer is None:
                    return files, True
                items, following = answer
                for item in items:
                    seen += 1
                    changed = _changed(item)
                    if changed is None:
                        incomplete = True
                    else:
                        files.append(changed)
                if following is None:
                    if incomplete or seen > cap:
                        return files[:cap], True
                    return files, not self._counted(client, number, seen)
                if seen >= cap or not items:
                    return files[:cap], True  # more past the cap, or a page that says nothing
                page = following
            return files[:cap], True  # the page bound: more named, not read

        return self._read(read)

    def _counted(self, client: gitlab.GitLab, number: int, seen: int) -> bool:
        """Whether the merge request's own count of changed files is `seen` (`pull_files`);
        keeps that read's diff base for `merge_base`."""
        mr = client.merge_request(number)
        if not isinstance(mr, dict):
            return False
        refs = mr.get("diff_refs")
        base = _text(refs.get("base_sha")) if isinstance(refs, dict) else None
        self._base = (number, base)
        count = mr.get("changes_count")
        return (
            isinstance(count, str) and _DIGITS.fullmatch(count) is not None and int(count) == seen
        )

    def merge_base(self, number: int) -> str | None:
        """The commit the merge request's diff was taken against (`diff_refs.base_sha`), the
        base a contract file's deleted lines are read in (§17.3); None when GitLab does not
        say. The one `pull_files` just read for its count is taken as it is, unread again."""
        kept, self._base = self._base, None
        if kept is not None and kept[0] == number:
            return kept[1]

        def read(client: gitlab.GitLab) -> str | None:
            mr = client.merge_request(number)
            refs = mr.get("diff_refs") if isinstance(mr, dict) else None
            return _text(refs.get("base_sha")) if isinstance(refs, dict) else None

        return self._read(read)

    def file_at(self, repository: str, path: str, ref: str, cap: int) -> bytes | None:
        """A file at a commit, as `forge.Forge.file_at`: None when it is not there, over `cap`
        bytes `ValueError`."""
        del repository
        try:
            return self._read(lambda client: client.raw_file(path, ref, cap))
        except gitlab.FileTooLarge:
            raise ValueError("too large") from None

    def deployment(self, repository: str, deployment_id: int) -> dict[str, Any] | None:
        """A deployment as GitLab has it, in `forge.Forge.deployment`'s shape: `environment`
        its environment's name, `state` GitLab's status, `log_url` its job's page as GitLab
        names it (the caller keeps it only on the project's host, §17.4.1). None when GitLab
        does not have it."""
        del repository

        def read(client: gitlab.GitLab) -> dict[str, Any] | None:
            found = client.deployment(deployment_id)
            if found is None:
                return None
            environment = found.get("environment")
            deployable = found.get("deployable")
            return {
                "id": deployment_id,
                "environment": (
                    _text(environment.get("name")) if isinstance(environment, dict) else None
                ),
                "sha": _text(found.get("sha")),
                "ref": _text(found.get("ref")),
                "state": _text(found.get("status")),
                "log_url": deployable.get("web_url") if isinstance(deployable, dict) else None,
            }

        return self._read(read)

    def repository_public(self) -> bool:
        """Whether GitLab names the project `public` (§16.9, §17.4.1): `internal` needs a
        sign-in on that GitLab and is not; an answer GitLab does not give, a refusal and a
        spent budget count as private."""
        try:
            return self._read(lambda client: client.visibility()) == "public"
        except forge.ForgeUnavailableError:  # `NotCoveredError` and the rest: not public
            return False
