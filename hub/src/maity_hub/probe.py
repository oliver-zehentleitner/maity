"""The forge probe (docs/api.md §11): cached observations, reports, the open release.

A read from the forge never happens inside a database transaction: the
cache is read, the forge is asked with no connection held, and the result
is written in a short transaction of its own. Observations live in
`forge_observation`, one row per (project, kind, ref); releases read them
from there (`releases.py`).

The worker is one thread per hub process. It probes a card right after its
report and, on its own interval, every report still without an observation
(on open cards of any age, and on cards closed within a day) and the open
release's pull requests and tag.

Whatever writes an observation (the worker, a report's probe, `GET /probe`)
compares it with the stored one under the project lock: a change to a ref
of the open release is announced there with `probe_observed`, and release
readiness is rechecked in the same transaction. So it does not matter who
saw a merge first.
"""

from __future__ import annotations

import contextlib
import enum
import itertools
import logging
import queue
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import Connection, Engine, false, or_, select, update
from sqlalchemy.exc import NoResultFound

if TYPE_CHECKING:
    from maity_hub.gitlab_probe import Reader

from maity_hub import (
    bounded,
    clock,
    forge,
    forge_access,
    merged,
    observations,
    public_pages,
    releases,
    rules,
    ticker,
    worker_runs,
)
from maity_hub import tables as t
from maity_hub.cards import CLOSED
from maity_hub.events import emit, lock_project, transaction
from maity_hub.instances import token
from maity_hub.principals import principal_id

log = logging.getLogger(__name__)

MAX_AGE = 60  # seconds an observation answers a read without asking the forge (§11)
FORCED_FLOOR = 30  # seconds before a `max_age=0` read asks the forge again (§11.4)
LINKS = "links"  # a job `(LINKS, project id)`: read that project's card links
INTERVAL = 300  # seconds between the worker's sweeps
MERGE_INTERVAL = 120  # seconds between the ticker's merge reads (§17.4)
REREAD_PER_ROUND = 15  # reports last seen open that one sweep reads again, 4+ requests each
REPORT_WINDOW = timedelta(days=1)  # closed cards whose report a sweep still tries to observe
# A commit's complete answer as given, beside its `commit` row (`_kept`); fits `kind`'s 16.
COMMIT_ANSWER = "commit_answer"

# Each round starts at another project: a round ends at the first read the forge
# does not answer, so a fixed order would leave the same projects unread each time.
# One position per kind of round: the sweep and the merge round, due together, must
# not take turns from one counter (each would start at the same project every time).
_turns: dict[str, itertools.count[int]] = {}
_turns_lock = threading.Lock()


def _rotated(items: list[Any], kind: str) -> list[Any]:
    if not items:
        return items
    with _turns_lock:
        shift = next(_turns.setdefault(kind, itertools.count())) % len(items)
    return items[shift:] + items[:shift]


class Observation:
    def __init__(
        self, data: dict[str, Any], observed_at: datetime, fresh: bool, changed: bool = False
    ) -> None:
        self.data, self.observed_at, self.fresh = data, observed_at, fresh
        self.changed = changed  # this read changed what is stored

    def shown(self) -> dict[str, Any]:
        """The shape of §11; a tag carries its own `observed_at` (§6.7 `release.tag`). A key
        the hub keeps for itself (`_…`, such as `gitlab_probe.FORK`) is never shown."""
        data = {k: v for k, v in self.data.items() if not k.startswith("_")}
        if "sha" in data:
            data["observed_at"] = clock.rfc3339(self.observed_at)
        return data

    def stamped(self) -> dict[str, Any]:
        """The shape with the time it was observed, for `details.last` and events."""
        return {**self.shown(), "observed_at": clock.rfc3339(self.observed_at)}


def _cached(conn: Connection, project_id: str, kind: str, ref: str) -> Any:
    return observations.row(conn, project_id, kind, ref)


def _read(fg: forge.Forge | Reader, repository: str, kind: str, ref: str) -> dict[str, Any]:
    """One read through `fg`: a `forge.Forge` on GitHub, a `gitlab_probe.Reader` for a
    GitLab project (the same names and arguments)."""
    try:
        if kind == "pr":
            return fg.pull_request(repository, int(ref))
        if kind == "branch":
            return fg.branch(repository, ref)
        if kind == "commit":
            return fg.commit(repository, ref)
        return fg.tag(repository, ref)
    except (KeyError, TypeError, AttributeError) as error:
        # An answer of another shape than the API documents: as good as none.
        raise forge.ForgeUnavailableError(
            f"the forge answered in an unexpected shape: {type(error).__name__}"
        ) from None


def _gitlab_of(fg: forge.Forge, project: Any) -> Reader | None:
    """None for a repository on `github.com`; a GitLab project's reads (`gitlab_probe.Reader`)
    while it has its token (§17.4.1). Anything else is not covered, and nothing is requested:
    the host of `repository.url` is a target only for a GitLab project, and only through its
    reader. The project's source choice decides, with the refusal it gives (`no_grant`,
    `token_rejected`, `host_not_listed`, `forge_not_github`)."""
    if forge.kind_of(project.repository_url) == "github":
        return None
    reader = fg.for_project(project.id)
    if reader.gitlab is not None and not reader.probes(project.repository_url):
        # A reader chosen for another URL (the repository changed meanwhile): its grant was
        # bound to that one, so this one has none yet.
        raise forge.NotCoveredError("no_grant")
    if reader.gitlab is None:
        raise forge.NotCoveredError(reader.refused or "forge_not_github")
    found: Reader = reader.gitlab
    return found


def _repository(project: Any, gitlab: Reader | None) -> str:
    """The name a read is made by: `owner/name` on GitHub, a GitLab project's full path."""
    return gitlab.path if gitlab is not None else forge.repository_of(project.repository_url)


def observe(
    engine: Engine,
    fg: forge.Forge,
    project: Any,
    kind: str,
    ref: str,
    max_age: int = MAX_AGE,
    floor: int = 0,
    keep_missing: bool = True,
) -> Observation:
    """The observation of one ref, from the cache when younger than `max_age`.

    `keep_missing=False` (a reader's `GET …/probe`): a ref the forge does not have is stored
    only where an observation of it is stored already; otherwise it is kept in the process
    for a while (`_remember`), never in the database.

    Raises `forge.ForgeUnavailableError` when the forge must be asked and
    does not answer; the caller decides what the last observation is worth.
    """
    gitlab = _gitlab_of(fg, project)
    cached = _young(engine, project, kind, ref, max_age, floor, keep_missing)
    if cached is not None:
        return cached
    # The time the read started: a slow read that began before a fast one is the
    # older observation, whenever it ends.
    observed_at = clock.now()
    fg = fg.for_project(project.id)  # the source that covers this project (§11.4)
    data = _read(gitlab or fg, _repository(project, gitlab), kind, ref)
    if not keep_missing and not data.get("found"):
        unstored = _unstored(engine, project, kind, ref, observed_at, data)
        if unstored is not None:
            return unstored
    return _put(engine, fg, project, kind, ref, observed_at, data)


# A ref the forge does not have, read by `GET …/probe` and named by no stored observation (no
# report, release or link of the project reads it), is not stored: it is kept here, per process,
# at most MISSING_KEPT of them and each for MISSING_SECONDS, so the cache, the forced read's floor
# and `details.last` answer as for a stored one while it lasts. Keyed by the repository URL too:
# a project that names another repository finds none of the old one's.
MISSING_KEPT = 1024
MISSING_SECONDS = 600
_missing: OrderedDict[tuple[str, str, str, str], tuple[datetime, dict[str, Any]]] = OrderedDict()
_missing_lock = threading.Lock()


def _missing_key(project: Any, kind: str, ref: str) -> tuple[str, str, str, str]:
    return (project.id, project.repository_url or "", kind, ref)


def _remembered(project: Any, kind: str, ref: str, seconds: float) -> Observation | None:
    """A not-found answer kept in the process, when younger than `seconds`."""
    with _missing_lock:
        kept = _missing.get(_missing_key(project, kind, ref))
    if kept is None or clock.now() - kept[0] >= timedelta(seconds=min(seconds, MISSING_SECONDS)):
        return None
    return Observation(dict(kept[1]), kept[0], fresh=False)


def _remember(
    project: Any, kind: str, ref: str, observed_at: datetime, data: dict[str, Any]
) -> None:
    with _missing_lock:
        key = _missing_key(project, kind, ref)
        current = _missing.get(key)
        if current is None or current[0] <= observed_at:
            bounded.put(_missing, key, (observed_at, data), MISSING_KEPT)


def _unstored(
    engine: Engine, project: Any, kind: str, ref: str, observed_at: datetime, data: dict[str, Any]
) -> Observation | None:
    """A not-found answer kept in the process instead of stored, unless the ref has a stored
    observation (None: the caller stores it as any other)."""
    with engine.connect() as conn:
        if _cached(conn, project.id, kind, ref) is not None:
            return None
    _remember(project, kind, ref, observed_at, data)
    return Observation(data, observed_at, fresh=True)


def _young(
    engine: Engine,
    project: Any,
    kind: str,
    ref: str,
    max_age: int,
    floor: int,
    keep_missing: bool,
) -> Observation | None:
    """The stored observation when younger than `max_age`, else `None`. For a reader's look
    (`keep_missing=False`) also a not-found answer kept in the process (`_remember`) where
    none is stored; the project's own reads never answer from it: they read the forge and
    store what it says, so a release, a link and a report rest on a stored row."""
    with engine.connect() as conn:
        row = _cached(conn, project.id, kind, ref)
    now = clock.now()
    # `floor`: a reader's forced fresh read (`max_age=0`) still waits FORCED_FLOOR, since
    # one source serves all of an owner's projects and its budget at the forge (§11.4).
    seconds = max(max_age, floor)
    if row is None:
        return None if keep_missing else _remembered(project, kind, ref, seconds)
    if now - row.observed_at < timedelta(seconds=seconds):
        return Observation(dict(row.data), row.observed_at, fresh=False)
    return None


def _put(
    engine: Engine,
    fg: forge.Forge,
    project: Any,
    kind: str,
    ref: str,
    observed_at: datetime,
    data: dict[str, Any],
) -> Observation:
    """Store one read that started at `observed_at`, unless a newer one is stored."""
    with _missing_lock:  # what is stored from now on answers for the ref
        _missing.pop(_missing_key(project, kind, ref), None)
    with transaction(engine) as conn:
        lock_project(conn, project.id)  # one writer per project: delete + insert is the upsert
        stored = _cached(conn, project.id, kind, ref)
        if stored is not None and stored.observed_at > observed_at:
            # A slower read that started earlier must not replace a newer one.
            return Observation(dict(stored.data), stored.observed_at, fresh=True)
        observations.replace(conn, project.id, kind, ref, observed_at, data)
        if kind == "tag" and data.get("found"):
            _mark_released(conn, project.id, ref, observed_at)
        observation = Observation(data, observed_at, fresh=True)
        observation.changed = stored is None or _state(stored.data) != _state(data)
        # A commit is read for its links and `?commit=` only: no release reads it (§6.13).
        if observation.changed and kind != "commit":
            # Announced only where a reader would act: a mergeable state that settles from
            # `unknown` to `mergeable`, or back, is stored and rechecked but wakes nobody.
            if stored is None or _waking(stored.data) != _waking(data):
                _announce_for_release(conn, fg, project.id, kind, ref, observation)
            releases.recheck(conn, project.id, fg)
    return observation


def required_check(project: Any, data: dict[str, Any] | None) -> dict[str, str] | None:
    """The project's required check on a `pr` or `commit` read (§6.6), from the checks that
    read already holds: no forge request of its own. Taken with the project's current name, so
    a `PATCH` of the name shows in the next observation without a read."""
    if data is None or not data.get("found"):
        return None
    return forge.required_check(
        project.repository_required_check, data.get("checks"), data.get("checks_detail")
    )


def shown(project: Any, kind: str, observation: Observation) -> dict[str, Any]:
    """An observation as §11 answers it: a `pr` carries `required_check` too."""
    data = observation.shown()
    if kind == "pr" and data.get("found"):
        data["required_check"] = required_check(project, observation.data)
    return data


class CommitObservation:
    """A commit with the default branch's head beside it (§6.13, §11 `?commit=`): one read
    of the commit, cached by its sha, and the same cached branch observation as §11's."""

    def __init__(self, data: dict[str, Any], observed_at: datetime, fresh: bool) -> None:
        self.data, self.observed_at, self.fresh = data, observed_at, fresh

    def shown(self) -> dict[str, Any]:
        """`{sha, found, checks, checks_detail, required_check, branch_head_sha, ahead}`."""
        return dict(self.data)

    def link(self) -> dict[str, Any]:
        """A commit link's `observed`: as `shown`, without `checks_detail`, with the time."""
        at = clock.rfc3339(self.observed_at)
        if not self.data.get("found"):
            return {"found": False, "observed_at": at}
        kept = ("found", "sha", "checks", "required_check", "branch_head_sha", "ahead")
        return {**{k: self.data.get(k) for k in kept}, "observed_at": at}


def observe_commit(
    engine: Engine,
    fg: forge.Forge,
    project: Any,
    sha: str,
    max_age: int = MAX_AGE,
    floor: int = 0,
    keep_missing: bool = True,
) -> CommitObservation:
    """A commit and the default branch's head, one complete read or none (§6.13, §11.4).
    `keep_missing` as for `observe`: a commit the forge does not have, read for a reader
    alone, is stored only where the commit has a stored observation.

    A spent budget (or a forge that does not answer) on either part raises, so the caller keeps
    the last observation: never `ahead: false` or `missing` from a partial read. A branch the
    forge refuses without the budget being spent reads as `branch_head_sha`/`ahead` null.

    The commit's own read is stored only once the branch read is in too: a read dropped
    after the commit part leaves no stored commit behind that `details.last` or a later
    round could take for a complete observation."""
    gitlab = _gitlab_of(fg, project)
    commit = _young(engine, project, "commit", sha, max_age, floor, keep_missing)
    if commit is None:
        observed_at = clock.now()
        source = fg.for_project(project.id)  # the source that covers this project (§11.4)
        data = _read(gitlab or source, _repository(project, gitlab), "commit", sha)
        if not data.get("found"):  # nothing more to read: complete as it is
            unstored = (
                None
                if keep_missing
                else _unstored(engine, project, "commit", sha, observed_at, data)
            )
            commit = unstored or _put(engine, source, project, "commit", sha, observed_at, data)
        else:
            head, branch = _branch_head(engine, fg, project, max_age, floor)
            commit = _put(engine, source, project, "commit", sha, observed_at, data)
            return _kept(engine, project, sha, _composed(project, sha, commit, head, branch))
    if not commit.data.get("found"):
        answer = CommitObservation({"sha": sha, "found": False}, commit.observed_at, commit.fresh)
        if not keep_missing:
            with engine.connect() as conn:
                stored = _cached(conn, project.id, COMMIT_ANSWER, sha) is not None
            if not stored:  # kept as the commit's own read is, in the process
                _remember(project, COMMIT_ANSWER, sha, answer.observed_at, answer.shown())
                return answer
        return _kept(engine, project, sha, answer)
    head, branch = _branch_head(engine, fg, project, max_age, floor)
    return _kept(engine, project, sha, _composed(project, sha, commit, head, branch))


def _branch_head(
    engine: Engine, fg: forge.Forge, project: Any, max_age: int, floor: int
) -> tuple[str | None, Observation | None]:
    """The default branch's head for a commit read, with its observation; `(None, None)` when
    the forge refuses the branch without the budget being spent. A spent budget or no answer
    raises: the commit read is dropped as a whole."""
    default = project.repository_default_branch or "main"
    try:
        branch = observe(engine, fg, project, "branch", default, max_age, floor)
    except forge.NotCoveredError:
        raise
    except forge.ForgeUnavailableError as error:
        if error.rate_limited or error.status is None or _provider_down(error):
            # A spent budget, no whole answer (a cut transfer, a timeout, whatever its head
            # said) or a server error: the read is dropped as a whole, and the round reads the
            # provider as it reads any other failed read (`_provider_down`, the same rule).
            raise
        return None, None  # refused (§6.13): null, never `ahead: false`
    return (branch.data.get("head_sha") if branch.data.get("found") else None), branch


def _composed(
    project: Any, sha: str, commit: Observation, head: str | None, branch: Observation | None
) -> CommitObservation:
    """A found commit with the default branch's head beside it, at the older read's time."""
    times = [commit.observed_at] + ([branch.observed_at] if branch is not None else [])
    fresh = commit.fresh and (branch is None or branch.fresh)
    data = {
        "sha": sha,
        "found": True,
        "checks": commit.data.get("checks"),
        "checks_detail": commit.data.get("checks_detail", []),
        "required_check": required_check(project, commit.data),
        "branch_head_sha": head,
        "ahead": None if head is None else head != sha,
    }
    return CommitObservation(data, min(times), fresh)


def _kept(engine: Engine, project: Any, sha: str, answer: CommitObservation) -> CommitObservation:
    """Store a complete commit answer as it was given, for `details.last` (§11): its own row
    of kind `COMMIT_ANSWER`, unless a newer one is stored or it is the stored one already. The
    commit and branch rows alone cannot tell it: a branch the forge refused leaves the older
    branch row in place, which a join would show as a definite `ahead`."""
    data = answer.shown()
    with _missing_lock:  # what is stored from now on answers for the commit
        _missing.pop(_missing_key(project, COMMIT_ANSWER, sha), None)
    with engine.connect() as conn:
        stored = _cached(conn, project.id, COMMIT_ANSWER, sha)
    if stored is not None and (
        stored.observed_at > answer.observed_at
        or (stored.observed_at == answer.observed_at and stored.data == data)
    ):
        return answer  # nothing newer to keep: no write on a cached read
    with transaction(engine) as conn:
        lock_project(conn, project.id)  # one writer per project: delete + insert is the upsert
        stored = _cached(conn, project.id, COMMIT_ANSWER, sha)
        if stored is not None and stored.observed_at > answer.observed_at:
            return answer  # a slower read that started earlier keeps the newer answer
        observations.replace(conn, project.id, COMMIT_ANSWER, sha, answer.observed_at, data)
    return answer


def last_commit(engine: Engine, project: Any, sha: str) -> CommitObservation | None:
    """The last complete commit answer however old, for `details.last`: the one `_kept`
    stored, refused-branch nulls included. `required_check` is taken with the project's
    current name, as on every read (§6.6)."""
    with engine.connect() as conn:
        row = _cached(conn, project.id, COMMIT_ANSWER, sha)
    if row is None:
        kept = _remembered(project, COMMIT_ANSWER, sha, MISSING_SECONDS)
        return None if kept is None else CommitObservation(kept.data, kept.observed_at, False)
    data = dict(row.data)
    if data.get("found"):
        data["required_check"] = required_check(project, data)
    return CommitObservation(data, row.observed_at, False)


def _announce_for_release(
    conn: Connection,
    fg: forge.Forge,
    project_id: str,
    kind: str,
    ref: str,
    observation: Observation,
) -> None:
    """`probe_observed` on the open release when the changed ref is one of its own."""
    card = releases.open_release(conn, project_id)
    if card is None:
        return
    if kind == "tag":
        own = ref == f"v{card.release_version}"
    elif kind == "pr":
        own = int(ref) in releases.pr_numbers(conn, card)
    else:
        own = False
    if own:
        emit(
            conn,
            project_id,
            "probe_observed",
            _audience(conn, card),
            {"task": card.id, "observations": {f"{kind}:{ref}": observation.stamped()}},
            subject=("task", card.id),
        )


def _mark_released(conn: Connection, project_id: str, ref: str, observed_at: datetime) -> None:
    """`released_at` once, when the found tag is a final release's, done or not (§6.1).
    A pre-release tag never marks it."""
    if not ref.startswith("v") or not releases.is_final(ref[1:]):
        return
    project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    if project.released_at is not None:
        return
    release = conn.execute(
        select(t.card.c.id).where(
            t.card.c.project_id == project_id,
            t.card.c.kind == "release",
            t.card.c.release_version == ref[1:],
        )
    ).first()
    if release is None:
        return
    conn.execute(
        update(t.project).where(t.project.c.id == project_id).values(released_at=observed_at)
    )
    rules.bump(
        conn,
        project,
        "state_changed",
        ["all"],
        {
            "old": project.state,
            "new": project.state,
            "reason": None,
            "released_at": clock.rfc3339(observed_at),
        },
        actor=None,
    )


def last(
    engine: Engine, project_id: str, kind: str, ref: str, project: Any = None
) -> Observation | None:
    """The stored observation, however old; with `project`, where none is stored, a
    not-found answer kept in the process (`_remember`) while it lasts."""
    with engine.connect() as conn:
        row = _cached(conn, project_id, kind, ref)
    if row is None:
        return None if project is None else _remembered(project, kind, ref, MISSING_SECONDS)
    return Observation(dict(row.data), row.observed_at, fresh=False)


def _project(engine: Engine, project_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(select(t.project).where(t.project.c.id == project_id)).first()


def _audience(conn: Connection, card: Any) -> list[str]:
    holder = principal_id(conn, card.claim_holder)
    # The holding instance, which the observation wakes; its team reads it (§8.2).
    return [*([token(holder, card.claim_instance)] if holder else []), "trust:admin"]


def _report_audience(conn: Connection, card_id: str, mismatch: bool, merged_pr: bool) -> list[str]:
    """Who a report's observation wakes (§8.2). Admins read every event anyway and are named
    only where they must act. A closed card has nothing left to do, unless the forge contradicts
    the report and the pull request did not end merged: a head that moved after the last report
    and was merged stays readable on the card and wakes nobody. Read after `merged.observed`,
    which may just have closed the card."""
    card = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
    closed = card.status in CLOSED
    if closed and (not mismatch or merged_pr):
        return []
    if mismatch:
        return _audience(conn, card)
    holder = principal_id(conn, card.claim_holder)
    return [token(holder, card.claim_instance)] if holder else []


# --- reports (§6.6) ---------------------------------------------------------------------------


def observe_report(engine: Engine, fg: forge.Forge, card_id: str, max_age: int = 0) -> bool:
    """Fill `report.observed` and `mismatch`; True when the card changed."""
    with engine.connect() as conn:
        card = conn.execute(select(t.card).where(t.card.c.id == card_id)).first()
    if card is None or not card.report or card.report.get("code") is False:
        return False
    project = _project(engine, card.project_id)
    fg = fg.for_project(project.id)
    if not fg.probes(project.repository_url):
        return False
    report = card.report
    branch = (
        observe(engine, fg, project, "branch", report["branch"], max_age)
        if report.get("branch")
        else None
    )
    pr_number = (
        (report.get("pr") or {}).get("number") if report.get("pr_status") == "found" else None
    )
    pr = observe(engine, fg, project, "pr", str(pr_number), max_age) if pr_number else None
    times = [o.observed_at for o in (branch, pr) if o is not None]
    if not times:
        return False
    observed = {
        "pr_state": pr.data.get("state") if pr else None,
        "pr_head_sha": pr.data.get("head_sha") if pr else None,
        "checks": pr.data.get("checks") if pr else None,
        # From the pull request's own check read (§6.6): no forge request of its own.
        "required_check": required_check(project, pr.data) if pr else None,
        "branch_head_sha": branch.data.get("head_sha") if branch else None,
        "observed_at": clock.rfc3339(max(times)),
    }
    # A pull request the forge does not have contradicts the report; a branch it no
    # longer has (deleted after the merge) does not. That is about `mismatch` only: a merge
    # closes a card on its own only by the pull request's own head branch and the rest of
    # `merged._not_its_own` (§6.6), never by what a branch read finds or misses.
    # A pull request from a fork: the reported branch lives in the fork, and a branch of its
    # name in the project's repository is another one, whose head contradicts nothing. On
    # GitLab a fork the token cannot see has no `head_repo`; its read says so (`_fork`).
    forked = bool(
        pr
        and pr.data.get("found")
        and (
            pr.data.get("_fork") is True
            or (
                pr.data.get("head_repo") is not None
                and str(pr.data["head_repo"]).lower() != merged.own_repository(project)
            )
        )
    )
    mismatch = bool(
        (pr and (not pr.data.get("found") or pr.data.get("head_sha") != report["pr"].get("head")))
        or (
            not forked
            and branch
            and branch.data["found"]
            and branch.data["head_sha"] != report.get("remote_head")
        )
    )
    with transaction(engine) as conn:
        lock_project(conn, card.project_id)
        current = conn.execute(select(t.card).where(t.card.c.id == card_id)).first()
        if current is None or not current.report:
            return False
        if _core(current.report) != _core(report):
            return False  # a newer report came in meanwhile; its own probe fills it
        stored = {**current.report, "observed": observed, "mismatch": mismatch}
        if stored == current.report:
            return False
        conn.execute(update(t.card).where(t.card.c.id == card_id).values(report=stored))
        # A merge closes the loop: told to the done authority, maybe closed (§6.6).
        merged.observed(conn, card_id, pr.data.get("merge_sha") if pr else None)
        if _seen(current.report) == _seen(stored):
            return True  # only the time moved on: stored, not announced again
        audience = _report_audience(conn, card_id, mismatch, observed["pr_state"] == "merged")
        # A new report starts with `observed: null`. Its first observation wakes only when it
        # differs from what the card's last one told the same readers, or contradicts this
        # report (a second wrong head is news). Otherwise it is still emitted, to nobody: the
        # owners' and admins' views read every event and show the report's new state (§8.2).
        first = current.report.get("observed") is None
        recent = _recent_observed(conn, card.project_id, card_id)
        told, baseline = _last_announced(recent, audience), _last_observed(recent)
        if not (_news(stored, told, baseline) or (first and mismatch)):
            audience = []
        emit(
            conn,
            card.project_id,
            "probe_observed",
            audience,
            {"task": card_id, "observed": observed, "mismatch": mismatch},
            subject=("task", card_id),
        )
        releases.recheck(conn, card.project_id, fg)
    return True


def _core(report: dict[str, Any]) -> dict[str, Any]:
    """The report as the agent sent it: two reports in the same second still differ. Compared
    as dicts, never as `merged.report_key` digests, which tell `1` from `1.0`."""
    return merged.as_sent(report)


def _never_observed(report: dict[str, Any]) -> bool:
    return report.get("code") is not False and report.get("observed") is None


def _last_seen_open(report: dict[str, Any]) -> bool:
    """A merge only shows when someone looks again (§6.6). A merged or closed pull request has
    nothing more to say."""
    if report.get("code") is False:
        return False
    return (report.get("observed") or {}).get("pr_state") == "open"


def _seen(report: dict[str, Any]) -> tuple[Any, Any]:
    observed = dict(report.get("observed") or {})
    observed.pop("observed_at", None)
    return observed, report.get("mismatch")


def _news(
    stored: dict[str, Any], told: tuple[Any, Any] | None, baseline: dict[str, Any] | None
) -> bool:
    """Whether the observation in `stored` tells the readers something `told` did not (§6.6,
    §8.2). A `required_check` counts only by its `status` under the same `name`, compared with
    `baseline`, the card's last stored observation whoever it woke: one whose name differs
    from the baseline's (it appears for the first time, a `PATCH` renamed it, also back to an
    earlier name, or cleared it to `null`) changes nothing on the forge and wakes nobody,
    whatever its status, and is the baseline for the next. So a status change after a rename,
    or after a new report on the same head, still wakes."""
    if told is None:
        return True
    seen, mismatch = _seen(stored)
    told_seen, told_mismatch = told
    if mismatch != told_mismatch:
        return True
    told_seen = dict(told_seen or {})
    rest = {k: v for k, v in seen.items() if k != "required_check"}
    if rest != {k: v for k, v in told_seen.items() if k != "required_check"}:
        return True
    new = seen.get("required_check")
    earlier = (baseline or {}).get("required_check")
    if new is None or earlier is None or earlier.get("name") != new.get("name"):
        return False
    return bool(earlier.get("status") != new.get("status"))


def _recent_observed(conn: Connection, project_id: str, card_id: str) -> list[Any]:
    """The card's latest ANNOUNCED_LOOKBACK `probe_observed` events, newest first, with their
    payload and audience; a redacted event says nothing and is left out. Both scans below run
    over the same rows, read once per observation."""
    e = t.event.c
    return list(
        conn.execute(
            select(e.payload, e.audience)
            .where(
                e.project_id == project_id,
                e.subject_type == "task",
                e.subject_id == card_id,
                e.kind == "probe_observed",
                e.redacted.is_(False),
            )
            .order_by(e.seq.desc())
            .limit(ANNOUNCED_LOOKBACK)
        ).all()
    )


def _last_observed(rows: list[Any]) -> dict[str, Any] | None:
    """The card's last stored report observation, as `_seen` reads it, whoever it woke (an
    event to nobody included); None when none is within the rows (`_recent_observed`). Every
    change of what an observation shows is emitted, so this is the observation before the one
    stored."""
    for row in rows:
        payload = row.payload or {}
        if "observed" in payload:
            seen: dict[str, Any] = _seen(payload)[0]
            return seen
    return None


# A card's latest `probe_observed` events read for the last one told to a report's readers. Past
# them it counts as never told, and the observation wakes again: a spare wake-up, never a lost one.
ANNOUNCED_LOOKBACK = 20


def _last_announced(rows: list[Any], audience: list[str]) -> tuple[Any, Any] | None:
    """What the card's last report observation told all of `audience` said, as `_seen` reads it,
    or None. An event that woke nobody, or not all of them (a card claimed anew, a mismatch now
    told to the admins too), told them nothing. A release card's own events carry
    `observations` instead and are passed over."""
    if not audience:
        return None
    for row in rows:
        payload = row.payload or {}
        if "observed" in payload and set(audience) <= set(row.audience or []):
            return _seen(payload)
    return None


# --- the open release (§6.7) ------------------------------------------------------------------


def observe_release(
    engine: Engine, fg: forge.Forge, project_id: str, max_age: int = MAX_AGE
) -> bool:
    """Refresh the open release's pull requests and tag; True when anything changed."""
    project = _project(engine, project_id)
    if project is None:
        return False
    fg = fg.for_project(project.id)
    if not fg.probes(project.repository_url):
        return False
    with engine.connect() as conn:
        card = releases.open_release(conn, project_id)
        if card is None:
            return False
        refs = [("pr", str(number)) for number in releases.pr_numbers(conn, card)]
    refs.append(("tag", f"v{card.release_version}"))
    changed = False
    for kind, ref in refs:  # each observe() announces and rechecks its own change
        changed = observe(engine, fg, project, kind, ref, max_age).changed or changed
    return changed


def _state(data: dict[str, Any]) -> tuple[Any, ...]:
    """The parts whose change is stored and rechecked; the observation time is not."""
    keys = ("found", "state", "head_sha", "checks", "mergeable", "merged_at", "sha")
    return tuple(data.get(k) for k in keys)


def _waking(data: dict[str, Any]) -> tuple[Any, ...]:
    """The parts whose change is announced (§8.2): as `_state`, but of `mergeable` only
    whether the pull request conflicts. The forge computes it lazily, so `unknown` and
    `mergeable` take turns on an unchanged pull request."""
    return (*_state(data)[:4], data.get("mergeable") == "conflicting", *_state(data)[5:])


# --- the worker --------------------------------------------------------------------------------


def observe_visibility(engine: Engine, fg: forge.Forge, project_id: str) -> None:
    """Store whether the forge reports the repository of a project with a public page public,
    whatever grant reads it (§16.9): the repository URL is on the page only while it is. A
    page that loses it is rendered again at once; one that gains it waits for its renders.
    The answer is stored only for the repository that was asked: a repository changed while
    the forge answered (`PATCH`, which clears the value) is looked at in the next round."""
    project = _project(engine, project_id)
    if project is None or project.public_page != "on" or project.repository_url is None:
        return
    if forge.kind_of(project.repository_url) == "github":
        public = fg.for_project(project_id).repository_public(
            forge.repository_of(project.repository_url)
        )
    elif forge.gitlab_project(project.repository_url, forge_access.hosts_of(fg)):
        # A GitLab project is asked through its own token; without one nothing reads it, which
        # counts as private, as a refusal does: only `public` is public (§17.4.1).
        reader = fg.for_project(project_id)
        public = reader.gitlab is not None and reader.gitlab.repository_public()
    else:
        # Off GitHub and GitLab the visibility is not asked (§11). A repository that is no
        # longer read (its host taken off the operator's list, or listed as another kind) is
        # no longer known public: a `true` from an earlier read is cleared, so the page stops
        # showing its URL (§16.9, fail closed). Nothing is asked for it.
        if project.repository_public is not True:
            return
        public = False
    with transaction(engine) as conn:
        lock_project(conn, project_id)
        current = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        if (
            current.public_page != "on"
            or current.repository_url != project.repository_url
            or public == current.repository_public
        ):
            return
        conn.execute(
            update(t.project).where(t.project.c.id == project_id).values(repository_public=public)
        )
        public_pages.touch(conn, "project", project_id, removal=not public)


def sweep(engine: Engine, fg: forge.Forge, stop: worker_runs.Stopping | None = None) -> None:
    """One round: the visibility of every public page's repository, then every report
    without an observation on an open card or one closed within REPORT_WINDOW, then every
    open release and the links, then the REREAD_PER_ROUND reports of such cards with the oldest
    observation whose pull request was last seen open. A set `stop` ends the round; a spent
    budget, a provider that does not answer (GitHub, or a GitLab host) and a source that took
    its share of the round leave out only their own projects (`_Sources`). A project no source
    covers says nothing about the others: only its
    own work is left out of the round, and its reports use none of the REREAD_PER_ROUND."""
    since = clock.now() - REPORT_WINDOW
    with engine.connect() as conn:
        projects = conn.execute(
            select(t.project.c.id, t.project.c.repository_url).where(
                t.project.c.repository_url.is_not(None)
            )
        ).all()
        cards = conn.execute(
            select(t.card.c.id, t.card.c.report, t.card.c.project_id).where(
                t.card.c.report.is_not(None),
                (t.card.c.closed_at.is_(None)) | (t.card.c.closed_at > since),
            )
        ).all()
        visible = list(
            conn.execute(
                select(t.project.c.id, t.project.c.repository_url, t.project.c.repository_public)
                .where(t.project.c.public_page == "on", t.project.c.repository_url.is_not(None))
                .order_by(t.project.c.id)
            ).all()
        )
    hosts = forge_access.hosts_of(fg)
    # Every repository the hub reads, and one it no longer reads that still counts as public
    # from an earlier read (a host taken off the list): that one is cleared, asking nothing.
    looked_at: list[str] = _rotated(
        [
            p.id
            for p in visible
            if forge.kind_of(p.repository_url) == "github"
            or forge.gitlab_project(p.repository_url, hosts)
            or p.repository_public is True
        ],
        "visibility",
    )
    # A GitLab project with its token too (§17.4.1): its reports, its release and its card
    # links (merge requests and commits of its own path). Its merges are `merge_sweep`'s.
    observable: set[str] = set()
    sources = _Sources()
    # Each round chooses from another project on, as the work below: choices that take long
    # at the front of the list would otherwise use the choices' share every round.
    for p in _rotated(sorted(projects, key=lambda r: r.id), "choices"):
        if stop is not None and stop.is_set():
            return
        try:
            chosen = sources.choose(fg, p.id, p.repository_url)
        except NoResultFound:
            continue  # deleted since the round read its projects
        if chosen is not None and chosen.probes(p.repository_url):
            observable.add(p.id)
    work: list[tuple[str, Callable[..., Any], tuple[Any, ...]]] = [
        (card.project_id, observe_report, (engine, fg, card.id, MAX_AGE))
        for card in cards
        if card.project_id in observable and _never_observed(card.report)
    ]
    order = _rotated(sorted(observable), "sweep")
    work += [(project_id, observe_release, (engine, fg, project_id)) for project_id in order]
    work += [(project_id, observe_links, (engine, fg, project_id)) for project_id in order]
    # Last and oldest first: these stay on the list while a pull request stays open, and must not
    # spend what a new report, a release or a link needs (§11.4). A read that stores a new
    # `observed_at` sends the report to the back, whichever replica made it.
    seen_open = sorted(
        (card for card in cards if card.project_id in observable and _last_seen_open(card.report)),
        key=lambda card: card.report["observed"].get("observed_at") or "",
    )
    # A repository that turned private comes off a public page whatever else the forge refuses
    # this round (§16.9): the visibility reads go first, for every project with a public page
    # (also one the hub can no longer read: that is private), and never end the round, since a
    # read the forge does not answer is stored as private.
    # A visibility read never ends a round, nor holds back the work below: a share of its own.
    seen = sources.fresh()
    for project_id in looked_at:
        if stop is not None and stop.is_set():
            return
        if project_id not in seen.of or seen.skipped(project_id):
            continue  # no reader chosen this round: its visibility waits for the next
        seen.timed(project_id, _guarded, observe_visibility, engine, fg, project_id)
    for owning_project, job, args in work:
        if stop is not None and stop.is_set():
            return
        if not sources.skipped(owning_project):
            sources.run(owning_project, job, *args)
    left = REREAD_PER_ROUND
    for card in seen_open:
        if left == 0 or (stop is not None and stop.is_set()):
            return
        if sources.skipped(card.project_id):
            continue
        answered = sources.run(card.project_id, observe_report, engine, fg, card.id, MAX_AGE)
        left -= 1 if answered else 0


def announce_merges(
    engine: Engine,
    fg: forge.Forge,
    project_id: str,
    delivery: str | None = None,
    named_pr: int | None = None,
    waited: dict[int, str | None] | None = None,
    reader: forge.Forge | None = None,
) -> int:
    """§17.4: the pull requests merged into the default branch since the ticker was
    switched on and not announced yet, each with its files and, for a contract file
    among them, that file at the merge commit and at the base; one item each. The
    forge is read with no connection held, and each item is written only if the
    ticker, its switch-on moment and the repository are still what was read. Returns
    how many were announced.

    A round reads at most 20 pages. When that cuts it, the next round goes on from the
    next page, until the interval since `scanned_until` (or the switch-on) has been read
    to its end; then `scanned_until` moves to the moment that scan began, so later
    rounds stop there. Nothing behind the bound is lost, and rounds stay short.

    A webhook delivery's id goes only on the merge it named (`named_pr`, or `waited`: the
    deliveries that waited for one scan, by the pull request each named); every other merge
    the same scan finds is the probe's own observation.

    A GitLab project with its token (§17.4.1) is scanned the same way through its reader
    (`gitlab_probe.Reader`, the same names and shapes), which asks the grant again before
    every request; its item names the merge request `!<n>`."""
    deliveries = dict(waited or {})
    if named_pr is not None:
        deliveries[named_pr] = delivery
    with engine.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
        scan = ticker.merge_scan(conn, project_id)
    conf = ticker.settings(project)
    # `reader`: the merge round's choice for the project; a delivery's job chooses here. Either
    # way the scan reads with it only while it is still the project's choice, asked at the
    # start and before each merge's reads: a change (a transfer, a grant's end) stops the scan
    # with its cursor kept, never reading with the old source or one the round left out.
    chooser, fg = fg, (reader if reader is not None else fg.for_project(project.id))
    if not conf["enabled"] or scan is None or not fg.probes(project.repository_url):
        return 0
    if not chooser.still_chosen(project.id, fg):
        return 0
    gitlab: Reader | None = fg.gitlab
    source: forge.Forge | Reader = gitlab or fg
    since = scan.merges_since
    lower = max(since, scan.scanned_until) if scan.scanned_until else since
    going_on = scan.resume_page is not None
    started = scan.round_started if going_on else clock.now()
    repository = _repository(project, gitlab)
    base = project.repository_default_branch or "main"
    # Admitted by their update after `lower`, merged after the switch-on (forge.merged_pulls).
    found, next_page = source.merged_pulls(
        repository, base, lower, start=scan.resume_page or 1, merged_after=since
    )
    if next_page is not None:
        log.info(
            "ticker: %s has more closed pull requests to read; the next round goes on from page %s",
            project.slug,
            next_page,
        )
    pulls = sorted(
        (p for p in found if p["base"] == base), key=lambda p: (p["merged_at"], p["number"])
    )
    written = 0
    for pr in pulls:
        with engine.connect() as conn:
            if ticker.existing(conn, project_id, f"merge:{pr['number']}") is not None:
                continue
        if not chooser.still_chosen(project.id, fg):
            # The project's source changed since the scan began (a transfer, a grant gone):
            # no further read with the old one. The cursor stays, so the next round reads
            # the rest with the new choice; what was written is not written twice.
            return written
        # §17.4: a missed merge more than an hour before delivery is discarded, and
        # the forge is not read for it. The round still ends in scan_done below.
        if ticker.missed_merge_too_old(pr["merged_at"], clock.now()):
            continue
        files, truncated = source.pull_files(repository, pr["number"])
        contract: dict[str, set[str] | None] = {}
        base_asked = False  # GitLab's diff base, asked at most once per merge request
        for f in files:
            # A renamed contract file is still a change of the contract (§17.3).
            named = [n for n in (f["path"], f["previous"]) if n in conf["contract_files"]]
            if not named:
                continue
            if f["patch"] is None or not pr["merge_sha"]:
                contract[named[0]] = None  # no file to read the sections in (§17.3)
                continue
            if gitlab is not None and pr["base_sha"] is None:
                # GitLab's list names no base: the merge request's own diff base, read only
                # for a merge that touches the contract, and once. Without one, the deleted
                # lines have no file to be read in, so the sections are unknown (§17.3).
                if not base_asked:
                    base_asked = True
                    pr = {**pr, "base_sha": gitlab.merge_base(pr["number"])}
                if pr["base_sha"] is None:
                    contract[named[0]] = None
                    continue
            contract[named[0]] = _contract_sections(source, repository, pr, f)
        merge = ticker.Merge(
            number=pr["number"],
            title=pr["title"],
            url=pr["url"],
            merge_sha=pr["merge_sha"],
            base=base,
            merged_at=pr["merged_at"],
            author=pr["author"],
            head=pr["head"],
            # A rename touches both places: the old path's owner hears of it too.
            paths=list(dict.fromkeys(p for f in files for p in (f["path"], f["previous"]) if p)),
            paths_truncated=truncated,
            contract=contract,
            public=pr.get("public") is True,
            sign="!" if gitlab is not None else "#",
        )
        with transaction(engine) as conn:
            lock_project(conn, project_id)
            current = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
            stale = (
                not ticker.settings(current)["enabled"]
                or ticker.merges_since(conn, project_id) != since
                or current.repository_url != project.repository_url
                or (current.repository_default_branch or "main") != base
            )
            if stale:
                # Switched off and on, or another repository or branch, while the forge
                # was asked: this round's reads answer for nothing any more.
                return written
            # The file reads may have taken the merge past the hour (§17.4). Exactly
            # one hour old is still delivered; the cursor moves either way.
            if ticker.missed_merge_too_old(merge.merged_at, clock.now()):
                continue
            if ticker.write_merge(conn, current, merge, deliveries.get(pr["number"])):
                written += 1
    with transaction(engine) as conn:
        lock_project(conn, project_id)
        # Only the round's own interval: a switch-off-and-on meanwhile starts anew.
        if ticker.merges_since(conn, project_id) == since:
            ticker.scan_done(conn, project_id, next_page, started)
    return written


class _Unchecked(enum.Enum):
    """`announce_deploy` called with no repository to hold its read to."""

    REPOSITORY = "unchecked"


UNCHECKED = _Unchecked.REPOSITORY


def announce_deploy(
    engine: Engine,
    fg: forge.Forge,
    project_id: str,
    deployment_id: int,
    delivery: str | None,
    reader: forge.Forge | None = None,
    expected_repository: str | None | _Unchecked = UNCHECKED,
) -> bool:
    """§17.4: a `deployment_status` delivery is a trigger, never a fact: the deployment and
    its latest status are read from the forge, and only a successful one is announced.

    `expected_repository` is the project's repository when the delivery came: a deployment id
    names a deployment of that repository only, so after a change of repository it announces
    nothing. `None` (a delivery while the project had none) matches no repository: it is never
    a wildcard. Only `UNCHECKED`, a direct call that names none, skips the check.

    A GitLab `Deployment Hook` (§17.4.1) reads the deployment through the project's reader,
    the grant asked again before every request; its `log_url`, the job's page, is kept only
    on the project's own host (`forge_webhook.gitlab_log_url`)."""
    from maity_hub import forge_webhook  # the webhook's module is the app's, loaded late

    with engine.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    if not ticker.settings(project)["enabled"] or (
        expected_repository is not UNCHECKED
        and (expected_repository is None or project.repository_url != expected_repository)
    ):
        return False
    # `reader`: the merge round's choice for the project (kept deployments); a delivery's job
    # chooses here. Either way an unanswered choice is no outcome, never an unauthenticated read.
    fg = reader if reader is not None else fg.for_project(project.id)
    if fg.choice_unanswered:
        raise forge.ForgeUnavailableError("the choice of the project's source had no answer")
    if not fg.probes(project.repository_url):
        return False
    gitlab: Reader | None = fg.gitlab
    found = (gitlab or fg).deployment(_repository(project, gitlab), deployment_id)
    if found is None or found["state"] != "success" or not found["environment"] or not found["sha"]:
        return False
    if gitlab is not None:
        found = {
            **found,
            "log_url": forge_webhook.gitlab_log_url(found["log_url"], project.repository_url),
        }
    with transaction(engine) as conn:
        # The row as the lock returns it, held to the write: a PATCH that switches the ticker
        # off or changes the repository commits before this, and is seen, or waits for it.
        # `write_deploy` locks the same row again in this transaction, which it already holds.
        current = lock_project(conn, project_id)
        if (
            not ticker.settings(current)["enabled"]
            or current.repository_url != project.repository_url
        ):
            return False  # switched off, or another repository, while the forge was asked
        return ticker.write_deploy(conn, current, found, delivery) is not None


def _contract_sections(
    fg: forge.Forge | Reader, repository: str, pr: dict[str, Any], changed: dict[str, Any]
) -> set[str] | None:
    """The touched sections of one contract file, or None when the hub cannot tell (a file
    over 1 MiB, a diff without its patch, §17.3)."""
    if changed["patch"] is None or not pr["merge_sha"]:
        return None
    try:
        after = fg.file_at(repository, changed["path"], pr["merge_sha"], ticker.CONTRACT_CAP)
        before = (
            fg.file_at(
                repository,
                changed["previous"] or changed["path"],
                pr["base_sha"],
                ticker.CONTRACT_CAP,
            )
            if pr["base_sha"]
            else None
        )
    except ValueError:
        return None
    if after is None:
        return None
    if before is None and ticker.changed_lines(changed["patch"])[1]:
        # Deleted lines belong to a section of the file at the base (§17.3); without that file
        # their sections cannot be told, and leaving them out would name fewer sections than
        # the merge touched. A file the merge adds has no deleted lines and reads as known.
        return None
    try:
        return ticker.sections(
            after.decode("utf-8"), before.decode("utf-8") if before else None, changed["patch"]
        )
    except UnicodeDecodeError:
        return None


def merge_sweep(
    engine: Engine,
    fg: forge.Forge,
    stop: worker_runs.Stopping | None = None,
    kept: KeptDeploys | None = None,
    scan: bool = True,
) -> None:
    """Every project with the ticker on and an observable repository (§17.4), a GitLab project
    with its token included (§17.4.1), and every project with `kept` deployments, in one
    rotated order. As in `sweep`, a scan not answered leaves out its source's projects (a
    spent budget) or its provider's (GitHub, or the GitLab host). `scan=False`: the kept
    deployments alone (another pod holds the round).

    A project's turn ends alone whatever it raises: its choice, the check that the reader is
    still the project's, its kept reads and its scan all run under that project's own
    handling. Kept deployments are read before the project's scan (`_read_kept`) with the
    reader chosen here, through `_Sources.run`, and are let go only on a definitive outcome
    (read from the forge, ticker off, repository changed) or a vanished project."""
    pending = {pid: kept.of(pid) for pid in kept.projects()} if kept is not None else {}
    wanted = set(pending)
    p = t.project.c
    ticker_on = p.id.in_(select(t.ticker_source.c.project_id)) if scan else false()
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                select(p.id, p.repository_url, p.settings).where(
                    or_(ticker_on, p.id.in_(sorted(wanted)))
                )
            ).all()
            scanned = (
                set(conn.execute(select(t.ticker_source.c.project_id)).scalars()) if scan else set()
            )
    except Exception:
        log.exception("probe: the merge round could not read its projects")
        return
    if kept is not None:
        for gone in wanted - {row.id for row in rows}:
            kept.drop_project(gone)  # a project that is gone has nothing left to read
    sources = _Sources()
    for row in _rotated(sorted(rows, key=lambda r: r.id), "merges"):
        if stop is not None and stop.is_set():
            return
        if kept is not None:
            # Definitive local discard conditions (ticker off, repository changed or removed)
            # apply before deferring for reader availability, so stale entries cannot survive
            # disablement or a repository change and replay later. A project without a
            # repository now matches no entry: `None` is never a wildcard.
            enabled = ticker.settings(row)["enabled"]
            for deployment_id, _delivery, repository_url, generation in pending.get(row.id, ()):
                if (
                    not enabled
                    or row.repository_url is None
                    or row.repository_url != repository_url
                ):
                    kept.forget(row.id, deployment_id, generation)
            if row.id not in scanned and not kept.of(row.id):
                continue
        try:
            chosen = sources.choose(fg, row.id, row.repository_url)
        except NoResultFound:
            if kept is not None:
                kept.drop_project(row.id)  # deleted since the read above
            continue
        except Exception:
            log.exception("probe: choosing the source of a project failed")
            continue  # kept for the next round
        if chosen is None or chosen.choice_unanswered or not chosen.probes(row.repository_url):
            continue  # no source this round: the scan and the kept deployments wait
        # The kept deployments first: at most DEPLOYS_KEPT, one read each, so a scan that uses
        # the project's whole share never puts them off round after round. They read with the
        # reader chosen here, not a choice of their own.
        if kept is not None:
            go_on = _read_kept(engine, fg, chosen, sources, kept, row.id, stop)
            if stop is not None and stop.is_set():
                return  # stopped during the kept reads: no scan is started
            if not go_on:
                continue  # deleted, skipped, or choice changed: this project's turn ended
        if row.id in scanned and not sources.skipped(row.id):
            # The scan reads with the reader chosen here; it asks again at its start and before
            # each merge's reads whether that is still the project's choice (`announce_merges`).
            sources.run(row.id, announce_merges, engine, fg, row.id, None, None, None, chosen)


def _read_kept(
    engine: Engine,
    base: forge.Forge,
    fg: forge.Forge,
    sources: _Sources,
    kept: KeptDeploys,
    project_id: str,
    stop: worker_runs.Stopping | None,
) -> bool:
    """The project's kept deployments, each read as its job would (`announce_deploy`) and
    within the round's rules (`_Sources.run`), with `fg`, the reader the round chose, only
    while it is still the project's choice (`Forge.still_chosen`, asked before each read
    inside the project's boundary): otherwise the rest waits for the next round, which chooses
    afresh. Returns False when the project's turn ended (stopped, skipped, deleted, or choice
    changed)."""
    for deployment_id, delivery, repository_url, generation in kept.of(project_id):
        if (stop is not None and stop.is_set()) or sources.skipped(project_id):
            return False  # kept for the next round
        try:
            still = base.still_chosen(project_id, fg)
        except NoResultFound:
            kept.drop_project(project_id)  # deleted since the choice: nothing left to read
            return False
        except Exception:
            log.exception("probe: checking the source of a project failed")
            return False  # kept for the next round
        if not still:
            return False  # its source changed meanwhile: kept for the next round's choice
        outcome: list[str] = []
        answered = sources.run(
            project_id,
            _deploy_once,
            engine,
            base,
            fg,
            project_id,
            deployment_id,
            delivery,
            repository_url,
            outcome,
        )
        if outcome == ["gone"]:
            kept.drop_project(project_id)
            return False
        if answered is True and not outcome:  # definitive outcome
            kept.forget(project_id, deployment_id, generation)
    return True


def _deploy_once(
    engine: Engine,
    base: forge.Forge,
    fg: forge.Forge,
    project_id: str,
    deployment_id: int,
    delivery: Any,
    repository_url: str,
    outcome: list[str],
) -> None:
    """`announce_deploy` for a kept deployment: the forge's own failures go to the round,
    a deleted project is noted as `gone` so its entries are let go and its turn ends, and
    any other failure (a database that does not answer) is said once and noted as `failed`,
    so the deployment stays kept."""
    try:
        announce_deploy(engine, base, project_id, deployment_id, delivery, fg, repository_url)
    except forge.ForgeUnavailableError:
        raise
    except NoResultFound:
        outcome.append("gone")
    except Exception as error:
        outcome.append("failed")
        log.warning("probe: a kept deployment's read failed: %s", type(error).__name__)


def observe_links(engine: Engine, fg: forge.Forge, project_id: str) -> int:
    """The project's card links (§6.13): its own repository's issues, pull requests and
    commits; a GitLab project's merge requests and commits (§17.4.1)."""
    from maity_hub.board import links  # board reads the views, which read the probe's rows

    return links.observe(engine, fg.for_project(project_id), project_id)


def _run(
    work: Callable[..., Any],
    args: tuple[Any, ...],
    project: tuple[set[str], str] | None = None,
    failed: list[forge.ForgeUnavailableError] | None = None,
) -> bool | None:
    """Run one piece of work and log what went wrong; the one except chain of `_guarded`
    and `_covered`. False when the forge did not answer. With `project` (the round's
    `not_covered` and the project's id), a repository no source covers is None instead,
    remembered there and logged with the project."""
    try:
        work(*args)
    except forge.ForgeUnavailableError as error:
        if project is not None and isinstance(
            error, (forge.NotCoveredError, forge.InvalidRepositoryError)
        ):
            # A URL that names no repository is that project's own fault, as a missing grant
            # is: left out for the round, never the end of the round for every later project.
            not_covered, project_id = project
            log.warning("probe: project %s: %s", project_id, error)
            not_covered.add(project_id)
            return None
        log.warning("probe: %s", error)  # the next round tries again
        if failed is not None:
            failed.append(error)
        return False
    except Exception:
        log.exception("probe: %s failed", work.__name__)
    return True


def _guarded(work: Callable[..., Any], *args: Any) -> bool:
    """Run one piece of work; False when the forge did not answer."""
    return bool(_run(work, args))


def _covered(
    not_covered: set[str],
    project_id: str,
    work: Callable[..., Any],
    *args: Any,
    failed: list[forge.ForgeUnavailableError] | None = None,
) -> bool | None:
    """`_guarded` for one project's work; None when no source covers its repository, which
    `not_covered` then remembers for the round. It costs the other projects nothing, and the line
    names the project, as the reason alone can't be told apart when several have it. A read the
    forge did not answer is False, and its error goes to `failed` when one is given."""
    return _run(work, args, (not_covered, project_id), failed)


QUEUE_MAX = 1000  # jobs waiting at once; past it a job is left to the rounds
DEPLOYS_KEPT = 16  # deployments kept per project for the next merge round when the queue is full
DEPLOY_PROJECTS_KEPT = 256  # projects with deployments kept so


class KeptDeploys:
    """Deployments whose delivery found the queue full, per project, read by the merge round
    (`merge_sweep`). Each carries its first delivery, its originating repository URL and a
    generation: a new delivery for a kept id raises the generation (even when the queue has
    room, via `refresh`), so a read that began before it lets go of nothing (`forget`)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # project -> deployment id -> (delivery, repository_url, generation)
        self._kept: OrderedDict[str, OrderedDict[int, tuple[Any, str, int]]] = OrderedDict()
        self._generations = itertools.count(1)

    def keep(self, project_id: str, deployment_id: int, delivery: Any, repository_url: str) -> int:
        """Keep one; at most DEPLOYS_KEPT per project and DEPLOY_PROJECTS_KEPT projects, the
        oldest going first. Returns how many went. `repository_url` is always a repository:
        a delivery while the project had none is never kept (`Worker.deploy_now`)."""
        with self._lock:
            kept = self._kept.setdefault(project_id, OrderedDict())
            self._kept.move_to_end(project_id)
            existing = kept.get(deployment_id)
            same = existing is not None and existing[1] == repository_url
            first = existing[0] if same and existing is not None else delivery
            kept[deployment_id] = (first, repository_url, next(self._generations))
            kept.move_to_end(deployment_id)
            dropped = 0
            while len(kept) > DEPLOYS_KEPT:
                kept.popitem(last=False)
                dropped += 1
            while len(self._kept) > DEPLOY_PROJECTS_KEPT:
                dropped += len(self._kept.popitem(last=False)[1])
            return dropped

    def refresh(
        self, project_id: str, deployment_id: int, delivery: Any, repository_url: str
    ) -> bool:
        """If `(project_id, deployment_id)` is already kept, raise its generation so an
        in-flight kept read cannot clear it before the newer delivery is satisfied. A delivery
        for another repository replaces the entry: it is held to the newer repository."""
        with self._lock:
            kept = self._kept.get(project_id)
            if kept is None or deployment_id not in kept:
                return False
            existing = kept[deployment_id]
            first = existing[0] if existing[1] == repository_url else delivery
            kept[deployment_id] = (first, repository_url, next(self._generations))
            kept.move_to_end(deployment_id)
            return True

    def projects(self) -> list[str]:
        with self._lock:
            return list(self._kept)

    def of(self, project_id: str) -> list[tuple[int, Any, str, int]]:
        """The project's kept deployments as `(id, delivery, repository_url, generation)`,
        oldest first."""
        with self._lock:
            return [(d, v, r, g) for d, (v, r, g) in self._kept.get(project_id, {}).items()]

    def forget(self, project_id: str, deployment_id: int, generation: int) -> None:
        """Let one go, unless a delivery for it came since its read began (`generation`)."""
        with self._lock:
            kept = self._kept.get(project_id)
            if kept is not None and kept.get(deployment_id, (None, None, -1))[2] == generation:
                del kept[deployment_id]
                if not kept:
                    del self._kept[project_id]

    def drop_project(self, project_id: str) -> None:
        """The project is gone: what was kept for it reads nothing any more."""
        with self._lock:
            self._kept.pop(project_id, None)


NAMED_KEPT = 64  # deliveries one waiting merge scan keeps, by the pull request each names


SOURCE_SECONDS = 60.0  # a source's share of one round; past it, its work waits for the next
_monotonic = time.monotonic  # the round's own clock, which a test steps


CHOICE = "choice"  # the share the round's choices of a reader take together
GITHUB = "host:github"  # every GitHub source's one host


class _Sources:
    """One round's reads by source (§11.4), so that one source never holds up the others.

    A GitHub project's source is its reader's token (`forge.source_of`), a GitLab project's its
    own token; the provider is GitHub's one host or the GitLab project's host. A spent budget
    leaves out that source's projects for the rest of the round; a read the provider does not
    answer at all leaves out the provider's projects (every GitHub project, or the GitLab host's),
    and the others go on. Whatever answers, a source (on GitLab: a host) whose reads in this
    round took SOURCE_SECONDS together is left out for the rest of it: a slow one costs the others
    at most its share and one read's deadline. A piece of work that reads many times (the links)
    asks `share_used` between its reads and leaves the rest for the next round. The choice of a
    reader is charged too: to the source it found and to the choices' own share, past which the
    round takes only the choices already kept (`Forge.kept_for`)."""

    def __init__(self) -> None:
        # project -> (its source, its provider, what its time counts against)
        self.of: dict[str, tuple[str, str, str]] = {}
        self.not_covered: set[str] = set()  # projects no source covers (`_covered`)
        self.out: set[str] = set()  # sources and providers left out for the rest of the round
        self.spent: dict[str, float] = {}  # seconds each source, host or the choices took

    def fresh(self) -> _Sources:
        """The same readers, with every share whole again (the visibility reads)."""
        other = _Sources()
        other.of = self.of
        return other

    def note(self, project_id: str, chosen: forge.Forge) -> None:
        if chosen.gitlab is not None:
            host = f"host:{chosen.gitlab.host}"
            self.of[project_id] = (f"gitlab:{project_id}", host, host)
        else:
            source = f"github:{forge.source_of(chosen.token)}"
            self.of[project_id] = (source, GITHUB, source)

    def choose(
        self, fg: forge.Forge, project_id: str, url: str | None = None
    ) -> forge.Forge | None:
        """The project's reader, its choice timed; once the choices took their share, only one
        already kept, or one whose choice asks nothing of a forge (a repository off GitHub:
        GitLab's reader or a refusal, decided from the database alone); None: the project waits
        for the next round."""
        if CHOICE in self.out:
            kept = fg.kept_for(project_id)
            if kept is None and url is not None and forge.kind_of(url) != "github":
                kept = fg.for_project(project_id)
            if kept is not None:
                self.note(project_id, kept)
            return kept
        started = _monotonic()
        chosen = fg.for_project(project_id)
        took = _monotonic() - started
        self.note(project_id, chosen)
        self._charge(CHOICE, took)
        self._charge(self.of[project_id][2], took)
        return chosen

    def _charge(self, group: str, seconds: float) -> None:
        self.spent[group] = self.spent.get(group, 0.0) + seconds
        if self.spent[group] >= SOURCE_SECONDS and group not in self.out:
            self.out.add(group)
            log.warning("probe: a source took its share of the round; the rest waits")

    def skipped(self, project_id: str) -> bool:
        source, provider, group = self.of.get(project_id, ("", "", ""))
        return project_id in self.not_covered or bool({source, provider, group} & self.out)

    def timed(self, project_id: str, work: Callable[..., Any], *args: Any) -> Any:
        """`work(*args)`, its time counted against the project's source (or host); while it
        runs, `share_used` says whether that share is used up."""
        group = self.of.get(project_id, ("", "", ""))[2]
        started = _monotonic()
        _share.until = started + max(SOURCE_SECONDS - self.spent.get(group, 0.0), 0.0)
        try:
            return work(*args)
        finally:
            _share.until = None
            self._charge(group, _monotonic() - started)

    def run(self, project_id: str, work: Callable[..., Any], *args: Any) -> bool | None:
        """`_covered` for one project's work, timed; a read not answered leaves out what it
        says (above)."""
        failed: list[forge.ForgeUnavailableError] = []
        answered: bool | None = self.timed(
            project_id, lambda: _covered(self.not_covered, project_id, work, *args, failed=failed)
        )
        if answered is False:
            source, provider, _ = self.of.get(project_id, ("", "", ""))
            error = failed[0] if failed else None
            if error is not None and error.rate_limited:
                self.out.add(source)  # its budget is spent
            elif error is not None and _provider_down(error):
                self.out.add(provider)  # the forge itself does not answer
            else:
                # A refusal of this project's grant (a 401, a 403, a 404): its own, not the
                # forge's. Only this project sits out the round.
                self.not_covered.add(project_id)
        return answered


def _provider_down(error: forge.ForgeUnavailableError) -> bool:
    """Whether a read that was not answered says the forge itself is not answering, on a
    positive sign only: the transport found no answer at all (`unanswered`: no connection, a
    timeout, a body cut short) or the forge answered a 5xx. Anything else (a 4xx that is no
    rate limit, a GraphQL refusal, an answer of no shape) is about one grant or one read."""
    return error.unanswered or (error.status is not None and error.status >= 500)


_share = threading.local()  # until when the work a round is timing may read (`share_used`)


def share_used() -> bool:
    """Whether the round's work under way has used its source's share: a piece of work that
    reads many times (the links) stops between two reads then, and leaves what it has not read
    due for the next round. Outside a round, never."""
    until: float | None = getattr(_share, "until", None)
    return until is not None and _monotonic() >= until


class Worker:
    """A daemon thread: the cards to probe now, and a sweep every `interval` seconds.

    The queue holds at most QUEUE_MAX jobs, and each job at most once while it waits: a card's
    report, a project's merge scan, a project's deployment by its id, a project's links. A job
    asked again while it waits joins the waiting one (a merge scan keeps every named pull
    request's delivery, up to NAMED_KEPT); one that finds the queue full is left out, and the
    rounds take it up (reports, merges, links), as they do for a delivery that never came; a
    deployment, which no round reads, is kept and read by the merge round (`KeptDeploys`). The
    rounds that are due run before each job (`_step`)."""

    def __init__(self, engine: Engine, fg: forge.Forge, interval: float = INTERVAL) -> None:
        self.engine, self.fg, self.interval = engine, fg, interval
        # A card id to probe, (LINKS, project), ("merges", project) or ("deploy", project, id);
        # what it carries waits in `_pending` under the same key.
        self.jobs: queue.Queue[str | tuple[Any, ...] | None] = queue.Queue(maxsize=QUEUE_MAX)
        self.stopping = threading.Event()
        self._pending: dict[str | tuple[Any, ...], Any] = {}
        self._pending_lock = threading.Lock()
        self.kept = KeptDeploys()  # deployments the queue had no room for
        self._next_sweep = clock.now()
        self._next_merges = clock.now()
        self.thread = threading.Thread(target=self._run, name="maity-probe", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        if self.thread.is_alive():
            self.stopping.set()  # a sweep stops between two reads, the queue after a job
            with contextlib.suppress(queue.Full):  # a full queue: the job's end looks too
                self.jobs.put_nowait(None)
            self.thread.join(timeout=forge.TIMEOUT * 3)

    def _offer(
        self,
        key: str | tuple[Any, ...],
        payload: Any = None,
        join: Callable[[Any], None] | None = None,
        supersedes: Callable[[Any], bool] | None = None,
    ) -> None:
        """Queue `key` unless it waits already (then `join` adds to what it carries, or
        `payload` takes the place of what it carries when `supersedes` says the waiting one
        is obsolete); never waits, and leaves a job out when the queue is full."""
        with self._pending_lock:
            if key in self._pending:
                if supersedes is not None and supersedes(self._pending[key]):
                    self._pending[key] = payload
                elif join is not None:
                    join(self._pending[key])
                return
            try:
                # Queued and marked waiting in one step: an ask that joins it finds a job
                # that is on the queue, never one about to be left out.
                self.jobs.put_nowait(key)
            except queue.Full:
                full = True
            else:
                full = False
                self._pending[key] = payload
            # No round reads a deployment of its own: one the queue has no room for is kept,
            # and the merge round reads it (`merge_sweep`).
            deploy = full and isinstance(key, tuple) and key[0] == "deploy"
        # A deploy job carries `(delivery, repository_url)` (`deploy_now`).
        dropped = (
            self.kept.keep(key[1], key[2], *payload) if deploy and isinstance(key, tuple) else 0
        )
        if full:
            log.warning("probe: the queue is full; a %s job waits for the next round", _kind(key))
        if dropped:
            log.warning("probe: %s kept deploy job(s) dropped, past the bound", dropped)

    def _taken(self, key: str | tuple[Any, ...]) -> Any:
        """What a job carries, as it leaves the queue: a later ask queues it anew."""
        with self._pending_lock:
            return self._pending.pop(key, None)

    def report_stored(self, card_id: str) -> None:
        """Called after a report's transaction committed; never waits on the forge."""
        self._offer(card_id)

    def merges_now(self, project_id: str, delivery: str | None, number: int | None) -> None:
        """A verified `pull_request` delivery naming pull request `number`: look for
        merges now (§17.4). One scan per project waits; each delivery stays on the merge
        it named (`origin.delivery`)."""
        named: dict[int, str | None] = {} if number is None else {number: delivery}

        def join(waiting: dict[int, str | None]) -> None:
            if number is not None and number not in waiting and len(waiting) < NAMED_KEPT:
                waiting[number] = delivery

        self._offer(("merges", project_id), named, join)

    def deploy_now(
        self,
        project_id: str,
        deployment_id: int,
        delivery: str | None,
        repository_url: str | None,
    ) -> None:
        """A verified `deployment_status` delivery: read that deployment now (§17.4). One read
        per deployment waits; a second delivery for it adds nothing. A delivery for an already-kept
        deployment refreshes its generation even when the queue has room, so an in-flight kept read
        does not clear the entry before the newer obligation is satisfied.

        `repository_url` is the project's repository when the delivery came. The job and a kept
        entry carry it, and the read announces nothing once the project has another one. A
        delivery while the project has none is dropped: a deployment id names a deployment of
        one repository, so it cannot be held to a repository attached later. Two repositories
        can number their deployments alike, so a delivery from another repository than the
        waiting job's takes that job's place (the waiting one would read nothing)."""
        if repository_url is None:
            return
        self.kept.refresh(project_id, deployment_id, delivery, repository_url)

        def supersedes(waiting: tuple[str | None, str]) -> bool:
            return waiting[1] != repository_url

        self._offer(
            ("deploy", project_id, deployment_id), (delivery, repository_url), None, supersedes
        )

    def links_added(self, project_id: str) -> None:
        """Called after a link was added and committed: read that project's links soon
        (§6.13). One job per project waits at a time, however many links were added."""
        self._offer((LINKS, project_id))

    def _after(self, seconds: float) -> datetime:
        """The next round, after the interval. A spent budget holds only its own source's
        projects in a round (`_Sources`), so no source's reset holds back the others'."""
        return clock.now() + timedelta(seconds=seconds)

    def _claimed(self, name: str, interval: float, work: Callable[..., Any]) -> bool:
        """A sweep once per interval across the pods; the jobs below stay on the pod that took
        the webhook, their writes are deduplicated already (`dedupe_key`). Whether this pod
        held the claim and ran it."""
        try:
            with worker_runs.claim(self.engine, name, interval, self.stopping) as held:
                if held is not None:
                    _guarded(work, self.engine, self.fg, held)
                    return True
        except Exception:
            log.exception("probe: claiming %s failed", name)
        return False

    def _run(self) -> None:
        while self._step():
            pass

    def _step(self) -> bool:
        """The rounds that are due, then one job if one comes before the next is due. The
        rounds are looked at before every job, so jobs that keep coming never hold them off.
        False once the worker stops."""
        if self.stopping.is_set():
            return False
        self._due_rounds()
        due = min(self._next_sweep, self._next_merges)
        wait = max(0.0, (due - clock.now()).total_seconds())
        try:
            job = self.jobs.get(timeout=wait)
        except queue.Empty:
            return True
        if job is None or self.stopping.is_set():
            return False
        self._do(job)
        return True

    def _merge_round(self) -> None:
        """The merge round, with this pod's kept deployments in it (`merge_sweep`). The
        deployments were kept on this pod, so when another pod holds the round, this one reads
        its kept deployments alone, through the same path."""
        kept = self.kept

        def merges(engine: Engine, fg: forge.Forge, held: Any) -> None:
            merge_sweep(engine, fg, held, kept=kept)

        if not self._claimed("probe-merges", MERGE_INTERVAL, merges) and kept.projects():
            _guarded(merge_sweep, self.engine, self.fg, self.stopping, kept, False)

    def _due_rounds(self) -> None:
        if clock.now() >= self._next_merges and not self.stopping.is_set():
            self._merge_round()
            self._next_merges = self._after(MERGE_INTERVAL)
        if clock.now() >= self._next_sweep and not self.stopping.is_set():
            self._claimed("probe-sweep", self.interval, sweep)
            self._next_sweep = self._after(self.interval)

    def _do(self, job: str | tuple[Any, ...]) -> None:
        """One job off the queue, with what it carried while it waited."""
        carried = self._taken(job)
        if isinstance(job, str):
            _guarded(observe_report, self.engine, self.fg, job, 0)
        elif job[0] == LINKS:
            _guarded(observe_links, self.engine, self.fg, job[1])
        elif job[0] == "merges":
            _guarded(announce_merges, self.engine, self.fg, job[1], None, None, carried)
        else:
            # `(delivery, repository_url)`, from `deploy_now`: the read is held to the
            # repository the delivery came for, as a kept read is (`_deploy_once`).
            delivery, repository_url = carried
            _guarded(
                announce_deploy,
                self.engine,
                self.fg,
                job[1],
                job[2],
                delivery,
                None,
                repository_url,
            )


def _kind(key: str | tuple[Any, ...]) -> str:
    """A job's kind for the log, never its ids."""
    return "report" if isinstance(key, str) else str(key[0])
