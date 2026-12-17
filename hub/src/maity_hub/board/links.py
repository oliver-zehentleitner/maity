"""Card links (docs/api.md §6.13): forge issues, pull requests and commits, and plain URLs.

The hub parses a forge URL itself and never takes a title or state from the client;
it observes only links that name the project's own repository.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import Connection, Engine, insert, select, update

from maity_hub import clock, forge
from maity_hub import tables as t
from maity_hub.chunks import slices
from maity_hub.errors import ApiError, invalid
from maity_hub.ids import new_id
from maity_hub.models import Strict
from maity_hub.plain_text import plain

MAX_LINKS = 20
URL_MAX = 2048
LABEL_MAX = 200
KINDS = ("issue", "pr", "commit", "url")
FORGE_KINDS = ("issue", "pr", "commit")
# GitHub (`forge.HOSTS`): the path segment that names each kind.
_PATHS = {"issues": "issue", "pull": "pr", "commit": "commit"}
# A GitLab project (§17.4.1), on a host the operator's read list names `gitlab`: the segment
# after the project's `/-/`. No issue: a GitLab issue is no forge link (`not_a_forge_url`).
_GITLAB_PATHS = {"merge_requests": "pr", "commit": "commit"}
GITLAB_SEGMENTS = (2, 22)  # a GitLab project's path, as §6.1 stores one
REPOSITORY_MAX = 255  # `card_link.repository`: a longer GitLab path takes no forge link
# A commit by its full sha: heads are compared whole, never as a prefix (§6.13).
_SHA = re.compile(r"[0-9a-fA-F]{40}")
_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,100}")
_NUMBER = re.compile(r"[1-9][0-9]{0,9}")
NUMBER_MAX = 2**31 - 1  # what the forge's API takes as a number


class LinkIn(Strict):
    """A link as a request names it: `{kind: issue|pr|commit, forge_url}` or `{kind: url,
    url, label?}`."""

    kind: str
    forge_url: str | None = Field(default=None, max_length=URL_MAX)
    url: str | None = Field(default=None, max_length=URL_MAX)
    label: str | None = Field(default=None, max_length=LABEL_MAX)
    # The hub's own read, never the client's (§6.13).
    title: Any = None
    state: Any = None
    observed: Any = None

    @field_validator("title", "state", "observed", mode="before")
    @classmethod
    def _read_only(cls, _value: Any) -> Any:
        raise PydanticCustomError("read_only", "observed by the hub")


class LinkError(ValueError):
    """A link the contract refuses; `code` is the `details.fields` value."""

    def __init__(self, field: str, code: str) -> None:
        super().__init__(f"{field}: {code}")
        self.field = field
        self.code = code


@dataclass(frozen=True)
class ForgeRef:
    forge: str
    repository: str  # owner/name
    number: int | None  # None for a commit, named by `sha`
    kind: str  # issue, pr or commit
    url: str  # normalised: no trailing slash, a commit's sha in lower case
    sha: str | None = None  # a commit's, lower case


def _plain_https(url: str, field: str) -> urllib.parse.SplitResult:
    """`https`, a host, no user info; what every link URL must be. No white space and
    nothing the plain-text rule refuses (§1.7.1), in the path too: a hidden character
    would make the link another than it reads."""
    if len(url) > URL_MAX or any(c.isspace() for c in url) or not plain(url):
        raise LinkError(field, "not_a_url")
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port  # noqa: B018  # a port that is no number raises here, not later
    except ValueError:  # a broken host ("[x"), a port that is no number
        raise LinkError(field, "not_a_url") from None
    if parts.scheme != "https" or not parts.hostname:
        raise LinkError(field, "not_https")
    if "@" in parts.netloc:
        raise LinkError(field, "user_info")
    return parts


def parse_forge(
    url: str, kind: str, repository_url: str | None, hosts: Iterable[tuple[str, str]] = ()
) -> ForgeRef:
    """A forge link's URL as §6.13 accepts it, checked against the project's repository:
    `not_a_forge_url`, `kind_mismatch` or `foreign_repository` otherwise. `hosts` is the
    operator's read list (`MAITY_FORGE_HOSTS`, §16.14): on a host it lists as `gitlab`, a
    GitLab merge request or commit of the project's own path (§17.4.1)."""
    try:
        parts = _plain_https(url, "forge_url")
    except LinkError:
        raise LinkError("forge_url", "not_a_forge_url") from None
    if parts.query or parts.fragment or parts.port is not None:
        raise LinkError("forge_url", "not_a_forge_url")
    # An empty `?`, `#` or port leaves no part behind, and `hostname` lower-cases before any
    # check (the Kelvin sign U+212A turns into `k`): refused as §6.1 refuses them in a URL.
    if "?" in url or "#" in url or ":" in parts.netloc or not parts.netloc.isascii():
        raise LinkError("forge_url", "not_a_forge_url")
    host = parts.hostname or ""
    forge_kind = forge.HOSTS.get(host)
    if forge_kind is None and forge.listed_kind(f"https://{host}/", hosts) == "gitlab":
        return _parse_gitlab(parts.path, host, kind, repository_url, hosts)
    segments = parts.path.removesuffix("/").split("/")
    if forge_kind is None or len(segments) != 5 or segments[0] != "":
        raise LinkError("forge_url", "not_a_forge_url")
    _, owner, name, what, number = segments
    if what == "commit":
        good = bool(_SHA.fullmatch(number))
    else:
        good = bool(_NUMBER.fullmatch(number)) and int(number) <= NUMBER_MAX
    if not _SEGMENT.fullmatch(owner) or not _SEGMENT.fullmatch(name) or what not in _PATHS:
        good = False
    if not good:
        raise LinkError("forge_url", "not_a_forge_url")
    if _PATHS[what] != kind:
        raise LinkError("forge_url", "kind_mismatch")
    if repository_url is None or forge.kind_of(repository_url) != forge_kind:
        raise LinkError("forge_url", "foreign_repository")
    project_owner = forge.repository_of(repository_url).split("/")[0]
    if owner.lower() != project_owner.lower():
        raise LinkError("forge_url", "foreign_repository")
    sha = number.lower() if what == "commit" else None
    return ForgeRef(
        forge=forge_kind,
        repository=f"{owner}/{name}",
        number=None if sha else int(number),
        kind=kind,
        url=f"https://{host}/{owner}/{name}/{what}/{sha or number}",
        sha=sha,
    )


def gitlab_own(
    repository_url: str | None, hosts: Iterable[tuple[str, str]]
) -> tuple[str, str] | None:
    """`(host, path)` of the project's repository when it is a GitLab project (§17.4.1: its host
    on the operator's read list as `gitlab`), as §6.1 stores the URL; None otherwise."""
    if repository_url is None or not forge.gitlab_project(repository_url, hosts):
        return None
    try:
        stored = forge.stored_repository_url(repository_url)
    except forge.RepositoryURLError:  # a row stored before the check names no project
        return None
    host, _, path = stored.removeprefix("https://").partition("/")
    return host, path


def _parse_gitlab(
    path: str, host: str, kind: str, repository_url: str | None, hosts: Iterable[tuple[str, str]]
) -> ForgeRef:
    """`https://{host}/{path}/-/merge_requests/{iid}` or `…/-/commit/{sha}` (§17.4.1), `{path}`
    2 to 22 segments as §6.1 takes them, one optional trailing `/`. Any other page, an issue
    included, is `not_a_forge_url`; another project, the same group's included, or a project
    that is no GitLab project on this host, `foreign_repository`. Stored with the project's own
    path as stored, so the same merge request in another case is the same link."""
    segments = path.removesuffix("/").split("/")
    if segments[0] != "" or "-" not in segments:
        raise LinkError("forge_url", "not_a_forge_url")
    at = segments.index("-")
    project, rest = segments[1:at], segments[at + 1 :]
    low, high = GITLAB_SEGMENTS
    if not low <= len(project) <= high or not all(forge.valid_segment(s) for s in project):
        raise LinkError("forge_url", "not_a_forge_url")
    if len(rest) != 2 or rest[0] not in _GITLAB_PATHS:
        raise LinkError("forge_url", "not_a_forge_url")
    what, ref = rest
    if what == "commit":
        good = bool(_SHA.fullmatch(ref))
    else:
        good = bool(_NUMBER.fullmatch(ref)) and int(ref) <= NUMBER_MAX
    if not good:
        raise LinkError("forge_url", "not_a_forge_url")
    if _GITLAB_PATHS[what] != kind:
        raise LinkError("forge_url", "kind_mismatch")
    own = gitlab_own(repository_url, hosts)
    if own is None or own[0] != host or own[1].lower() != "/".join(project).lower():
        raise LinkError("forge_url", "foreign_repository")
    if len(own[1]) > REPOSITORY_MAX:  # the column a link's repository is stored in
        raise LinkError("forge_url", "not_a_forge_url")
    sha = ref.lower() if what == "commit" else None
    return ForgeRef(
        forge="gitlab",
        repository=own[1],
        number=None if sha else int(ref),
        kind=kind,
        url=f"https://{own[0]}/{own[1]}/-/{what}/{sha or int(ref)}",
        sha=sha,
    )


def sha_of(row: Any) -> str:
    """A stored commit link's sha: the last segment of its URL, stored in lower case."""
    return str(row.url).rsplit("/", 1)[-1]


def check_url(url: str) -> str:
    """A `kind: url` link: `https`, at most 2048 characters, no user info."""
    _plain_https(url, "url")
    return url


def check_label(label: str | None) -> str | None:
    if label is None:
        return None
    if len(label) > LABEL_MAX or not plain(label):
        raise LinkError("label", "too_long" if len(label) > LABEL_MAX else "control_character")
    return label


def is_own_repository(
    ref: ForgeRef, repository_url: str | None, hosts: Iterable[tuple[str, str]] = ()
) -> bool:
    """Only the project's repository is ever read (§6.13); a GitLab link names no other
    (`_parse_gitlab`), while the project's repository is still the one it was made for."""
    if ref.forge == "gitlab":
        own = gitlab_own(repository_url, hosts)
        return own is not None and ref.url.lower().startswith(
            f"https://{own[0]}/{own[1]}/-/".lower()
        )
    if repository_url is None or forge.kind_of(repository_url) != ref.forge:
        return False  # the same owner/name on another host is another repository
    return forge.repository_of(repository_url).lower() == ref.repository.lower()


# --- stored links ---------------------------------------------------------------------------


def view(row: Any, members: dict[int, str]) -> dict[str, Any]:
    """A link as §6.13 shows it; `members` maps membership rows to member ids."""
    shown: dict[str, Any] = {"id": row.id, "kind": row.kind}
    if row.kind in FORGE_KINDS:
        shown.update(forge_url=row.url, forge=row.forge, repository=row.repository)
        if row.kind == "commit":
            shown.update(sha=sha_of(row))
        else:
            shown.update(number=row.number)
        shown.update(observed=public_observed(row.observed))
    else:
        shown.update(url=row.url, label=row.label)
    shown.update(added_by=members[row.added_by], added_at=clock.rfc3339(row.added_at))
    return shown


def rows_of(conn: Connection, card_ids: Iterable[str]) -> dict[str, list[Any]]:
    """Every card's links in the order they were added, in one query."""
    wanted = list(dict.fromkeys(card_ids))
    found: dict[str, list[Any]] = {card_id: [] for card_id in wanted}
    if not wanted:
        return found
    for row in conn.execute(
        select(t.card_link)
        .where(t.card_link.c.card_id.in_(wanted))
        .order_by(t.card_link.c.added_at, t.card_link.c.id)
    ):
        found[row.card_id].append(row)
    return found


def views_of(conn: Connection, card_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """`links` of several cards: two queries whatever their number (the board reads 200)."""
    from maity_hub.views import principal_ids  # views reads this module for task views

    rows = rows_of(conn, card_ids)
    members = principal_ids(conn, (r.added_by for found in rows.values() for r in found))
    return {card_id: [view(r, members) for r in found] for card_id, found in rows.items()}


def checked(
    link: Any, repository_url: str | None, hosts: Iterable[tuple[str, str]] = ()
) -> dict[str, Any]:
    """The columns of a link the request names, `LinkError` when the contract refuses it.
    `link` has `kind`, `forge_url`, `url`, `label` (a request model); `hosts` is the
    operator's read list (`parse_forge`)."""
    if link.kind not in KINDS:
        raise LinkError("kind", "unknown")
    if link.kind in FORGE_KINDS:
        if link.url is not None or link.label is not None or link.forge_url is None:
            raise LinkError("forge_url" if link.forge_url is None else "url", "not_with_kind")
        ref = parse_forge(link.forge_url, link.kind, repository_url, hosts)
        return {
            "kind": ref.kind,
            "url": ref.url,
            "label": None,
            "forge": ref.forge,
            "repository": ref.repository,
            "number": ref.number,
        }
    if link.forge_url is not None or link.url is None:
        raise LinkError("url" if link.url is None else "forge_url", "not_with_kind")
    return {
        "kind": "url",
        "url": check_url(link.url),
        "label": check_label(link.label),
        "forge": None,
        "repository": None,
        "number": None,
    }


def insert_link(conn: Connection, card_id: str, columns: dict[str, Any], added_by: int) -> Any:
    """Store one checked link, `already_linked` or `link_cap` refused by the caller first."""
    link_id = new_id("link")
    conn.execute(
        insert(t.card_link).values(
            id=link_id,
            card_id=card_id,
            **columns,
            observed=None,
            added_by=added_by,
            added_at=clock.now(),
        )
    )
    return conn.execute(select(t.card_link).where(t.card_link.c.id == link_id)).one()


def link_view(conn: Connection, row: Any) -> dict[str, Any]:
    from maity_hub.views import principal_ids  # views reads this module for task views

    return view(row, principal_ids(conn, [row.added_by]))


def add(
    conn: Connection,
    card: Any,
    body: LinkIn,
    repository_url: str | None,
    by: int,
    hosts: Iterable[tuple[str, str]] = (),
) -> dict[str, Any]:
    """Check and store one link on `card`; the link's view. The caller records and
    announces it (one `task_updated` per call, or the creation's one entry). `hosts` is the
    operator's read list (`parse_forge`)."""
    try:
        columns = checked(body, repository_url, hosts)
    except LinkError as error:
        raise invalid({error.field: error.code}) from None
    present = rows_of(conn, [card.id])[card.id]
    found = same(present, columns)
    if found is not None:
        raise ApiError(
            409, "already_linked", "the card has this link", {"link": link_view(conn, found)}
        )
    if len(present) >= MAX_LINKS:
        raise invalid({"links": "too_many"}, f"at most {MAX_LINKS} links per card")
    return link_view(conn, insert_link(conn, card.id, columns, by))


def same(rows: Sequence[Any], columns: dict[str, Any]) -> Any | None:
    """The link already on the card with this URL, compared as stored."""
    for row in rows:
        if row.url == columns["url"]:
            return row
    return None


# --- observation (the probe's worker only) ---------------------------------------------------

BATCH = 50  # items per forge read
TITLE_MAX = 200


def observed(link_kind: str, item: dict[str, Any] | None, at: str) -> dict[str, Any]:
    """The `observed` of a link from the forge's answer for its number (§6.13)."""
    if item is None:
        return {"found": False, "observed_at": at}
    is_pr = item["type"] == "PullRequest"
    if link_kind == "issue" and is_pr:
        return {"found": False, "reason": "kind_mismatch", "observed_at": at}
    if link_kind == "pr" and not is_pr:
        return {"found": False, "observed_at": at}
    state = "merged" if is_pr and item["merged"] else item["state"]
    return {"found": True, "title": item["title"][:TITLE_MAX], "state": state, "observed_at": at}


COMMIT_SHOWN = ("found", "sha", "checks", "required_check", "branch_head_sha", "ahead")

# Kept with a commit link's stored observation, never shown: the last `ahead` a read could
# tell, so a refused branch read (`ahead: null`) between two `true` is no new transition.
AHEAD_KNOWN = "_ahead_known"


# Kept with a stored observation, never shown: when the read behind it started, to the
# microsecond, so a slower read that started earlier never replaces it (`_store`).
# `observed_at` alone is to the second, too coarse for two reads of one round.
READ_AT = "_read_at"


def _read_mark(moment: datetime) -> str:
    """A read's start as a fixed-width UTC text that sorts as it compares."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")


def _older(new: dict[str, Any], stored: dict[str, Any] | None) -> bool:
    """Whether `new` comes from a read that started before the one `stored` holds: by
    `READ_AT` where both have it, else by `observed_at` (a row stored before `READ_AT`)."""
    if not stored:
        return False
    if isinstance(stored.get(READ_AT), str) and isinstance(new.get(READ_AT), str):
        return bool(stored[READ_AT] > new[READ_AT])
    before, now = stored.get("observed_at"), new.get("observed_at")
    return isinstance(before, str) and isinstance(now, str) and before > now


def public_observed(observation: dict[str, Any] | None) -> dict[str, Any] | None:
    """A stored observation as §6.13 shows it: without the hub's own bookkeeping keys."""
    if observation is None:
        return None
    return {k: v for k, v in observation.items() if not k.startswith("_")}


def _ahead_known(observation: dict[str, Any] | None) -> Any:
    """The last `ahead` a read could tell (`true` or `false`), `None` when none could yet."""
    observation = observation or {}
    if observation.get("ahead") is not None:
        return observation.get("ahead")
    return observation.get(AHEAD_KNOWN)


def _shown(observation: dict[str, Any] | None, kind: str = "issue") -> dict[str, Any] | None:
    """What `link_observed` compares and carries: `{found, title, state}`, on a `commit` link
    `{found, sha, checks, required_check, branch_head_sha, ahead}` (§8.2)."""
    if observation is None:
        return None
    keys = COMMIT_SHOWN if kind == "commit" else ("found", "title", "state")
    return {k: observation.get(k) for k in keys}


def _wakes_holder(kind: str, old: dict[str, Any] | None, new: dict[str, Any]) -> bool:
    """Whether a change wakes the card's holder: its `state`, or a commit link's `ahead`
    turning `true` (§6.13); an `ahead` that stays `true` wakes nobody again, also across a
    refused branch read (`null`) in between: `old` is the stored observation, compared by
    its last known `ahead`."""
    if kind == "commit":
        return new.get("ahead") is True and _ahead_known(old) is not True
    return (old or {}).get("state") != new.get("state")


def _oldest_first(rows: list[Any]) -> list[Any]:
    """The links never read first, then by their last read's start: a round that stops at its
    source's share (`probe.share_used`) leaves the newest read for later, and the next round
    starts where it stopped."""
    return sorted(rows, key=lambda r: ((r.observed or {}).get(READ_AT) or "", r.id))


def due(conn: Connection, project_id: str) -> list[Any]:
    """The project's forge links to read now: on cards not closed, and on a closed card
    once more after it closed, then never; a commit link only while its card is not closed
    (§6.13). The oldest read first (`_oldest_first`)."""
    rows = conn.execute(
        select(t.card_link, t.card.c.closed_at, t.card.c.claim_holder)
        .join(t.card, t.card.c.id == t.card_link.c.card_id)
        .where(t.card.c.project_id == project_id, t.card_link.c.kind.in_(FORGE_KINDS))
        .order_by(t.card_link.c.id)
    ).all()
    found = []
    for row in rows:
        if row.closed_at is not None:
            if row.kind == "commit":
                continue
            seen = (row.observed or {}).get("observed_at")
            if seen is not None and seen >= clock.rfc3339(row.closed_at):
                continue
        found.append(row)
    return _oldest_first(found)


def observe(engine: Engine, fg: forge.Forge, project_id: str) -> int:
    """Read the project's due links of its own repository, batched, and store what the
    forge said; `link_observed` on a change. A read that fails keeps every observation
    as it was (`forge.ForgeUnavailableError` goes to the caller). Returns the reads."""
    with engine.connect() as conn:
        project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    if project.repository_url is None:
        return 0
    if forge.kind_of(project.repository_url) != "github":
        # A GitLab project with its token (§17.4.1) through the probe's reads; any other
        # repository is not read (§6.13, §11).
        return _observe_gitlab(engine, fg, project)
    with engine.connect() as conn:
        own = forge.repository_of(project.repository_url).lower()
        wanted = [
            r
            for r in due(conn, project_id)
            if r.forge == "github" and (r.repository or "").lower() == own
        ]
    fg = fg.for_project(project_id)  # the source that covers this project (§11.4)
    if not fg.probes(project.repository_url):
        # No source reads it now (none covers it, or the choice had no answer): nothing is
        # asked, as for the probe's other reads; the links stay due.
        return 0
    # A commit read that is refused (a spent budget) leaves the round's issue and pull
    # request links still read; the refusal goes to the caller after them.
    refused: forge.ForgeUnavailableError | None = None
    reads = 0
    from maity_hub import probe  # the probe reads this module for its links

    # In `due`'s order, the oldest read first whatever the kind: a run of commit links, then
    # the issue and pull request links up to the next commit, in batches (`_runs`).
    for commits, rows in _runs(wanted):
        if probe.share_used():
            break  # the source's share of the round is used: the rest stays due for the next
        try:
            if commits:
                reads += _observe_commits(engine, fg, project, rows)
            else:
                reads += _observe_items(engine, fg, project, rows)
        except forge.ForgeUnavailableError as error:
            refused = _worse(refused, error)
            # A commit's spent budget (REST) leaves the items (GraphQL, a budget of its own).
            if not commits or _stops(error, spent_stops=False):
                break
    if refused is not None:
        raise refused
    return reads


def _stops(error: forge.ForgeUnavailableError, spent_stops: bool = True) -> bool:
    """Whether a commit run's failure ends the project's link reads at once, before its
    later runs: the forge did not answer (`probe._provider_down`), no source may read the
    repository any more (`NotCoveredError`: moved, a token rejected; a URL naming none),
    the token was refused (401), or a spent budget the later runs share (`spent_stops`).
    Any other refusal of one commit leaves the later runs read. A failed run of the other
    kinds always ends them."""
    from maity_hub import probe  # the probe reads this module for its links

    if probe._provider_down(error) or error.status == 401:
        return True
    if isinstance(error, (forge.NotCoveredError, forge.InvalidRepositoryError)):
        return True
    return error.rate_limited and spent_stops


def _severity(error: forge.ForgeUnavailableError) -> int:
    """How much of the round a failed read takes out, in `probe._Sources.run`'s order: a
    spent budget its source, else no answer or a 5xx the provider, else the project alone."""
    from maity_hub import probe  # the probe reads this module for its links

    if error.rate_limited:
        return 1
    return 2 if probe._provider_down(error) else 0


def _worse(
    kept: forge.ForgeUnavailableError | None, error: forge.ForgeUnavailableError
) -> forge.ForgeUnavailableError:
    """Of the errors a project's runs met, the one that takes out most, the first on a tie:
    a later, milder refusal never hides a forge that did not answer."""
    if kept is None or _severity(error) > _severity(kept):
        return error
    return kept


def _runs(rows: list[Any]) -> list[tuple[bool, list[Any]]]:
    """`rows` in their order, cut into runs of commit links and runs of the other kinds."""
    runs: list[tuple[bool, list[Any]]] = []
    for row in rows:
        commit = row.kind == "commit"
        if runs and runs[-1][0] == commit:
            runs[-1][1].append(row)
        else:
            runs.append((commit, [row]))
    return runs


def _observe_items(engine: Engine, fg: forge.Forge, project: Any, wanted: list[Any]) -> int:
    """One run of a GitHub project's issue and pull request links, in batches; stops at the
    source's share (`probe.share_used`). Returns the reads."""
    from maity_hub import probe  # the probe reads this module for its links
    from maity_hub.events import lock_project, transaction

    project_id = project.id
    reads = 0
    for batch in slices(wanted, BATCH):
        if probe.share_used():
            break  # the source's share of the round is used: the rest stays due for the next
        started = clock.now()
        at = clock.rfc3339(started)  # when the read started
        answer, public = fg.items(
            forge.repository_of(project.repository_url), sorted({r.number for r in batch})
        )
        reads += 1
        with transaction(engine) as conn:
            lock_project(conn, project_id)
            for row in batch:
                current = conn.execute(
                    select(t.card_link).where(t.card_link.c.id == row.id)
                ).first()
                if current is None:  # removed meanwhile
                    continue
                card = _card_now(conn, row.card_id)
                if card is None:
                    continue
                new = observed(row.kind, answer.get(row.number), at)
                # The one read after the card closed is stored and shown, and wakes nobody.
                holder = card.claim_holder if card.closed_at is None else None
                _store(conn, project_id, row, current, new, public, fg.via, holder, started)
    return reads


def _observe_gitlab(engine: Engine, fg: forge.Forge, project: Any) -> int:
    """A GitLab project's due links (§17.4.1): only while its own token reads it, and only the
    links of its own path. A merge request through the probe's `pr` read and its cache (the
    read a report's observation shares), a commit as on GitHub (`_observe_commits`). A read
    that fails keeps every observation as it was and goes to the caller. Returns the reads."""
    from maity_hub import probe  # the probe reads this module for its links

    reader = fg.for_project(project.id)  # the source that covers this project (§11.4)
    gitlab = reader.gitlab
    if gitlab is None or not reader.probes(project.repository_url):
        return 0
    own = f"https://{gitlab.host}/{gitlab.path}/-/".lower()
    with engine.connect() as conn:
        wanted = [
            r
            for r in due(conn, project.id)
            if r.forge == "gitlab" and str(r.url).lower().startswith(own)
        ]
    refused: forge.ForgeUnavailableError | None = None
    reads = 0
    # In `due`'s order, the oldest read first whatever the kind (`_runs`), as on GitHub.
    for commits, run in _runs(wanted):
        if probe.share_used():
            break  # the source's share of the round is used: the rest stays due for the next
        try:
            if commits:
                reads += _observe_commits(engine, reader, project, run)
            else:
                requests: dict[int, list[Any]] = {}
                for row in run:
                    if row.kind == "pr":
                        requests.setdefault(row.number, []).append(row)
                reads += _observe_requests(engine, reader, project, requests)
        except forge.ForgeUnavailableError as error:
            refused = _worse(refused, error)  # the worst goes to the round, whatever came first
            # One token and one budget for every run of a GitLab project: a spent one ends them.
            if not commits or _stops(error):
                break
    if refused is not None:
        raise refused
    return reads


def _observe_requests(
    engine: Engine, reader: forge.Forge, project: Any, requests: dict[int, list[Any]]
) -> int:
    """One run of a GitLab project's merge request links, one read each through the probe;
    stops at the source's share (`probe.share_used`). Returns the reads."""
    from maity_hub import probe  # the probe reads this module for its links
    from maity_hub.events import lock_project, transaction

    reads = 0
    for number, rows in requests.items():  # the oldest read first (`due`)
        if probe.share_used():
            break  # the source's share of the round is used: the rest stays due for the next
        read = probe.observe(engine, reader, project, "pr", str(number))
        reads += 1
        at = clock.rfc3339(read.observed_at)
        item = read.data
        new: dict[str, Any] = {"found": False, "observed_at": at}
        if item.get("found"):
            given = item.get("title")
            title = given[:TITLE_MAX] if isinstance(given, str) else ""
            new = {"found": True, "title": title, "state": item.get("state"), "observed_at": at}
        with transaction(engine) as conn:
            lock_project(conn, project.id)
            for row in rows:
                current = conn.execute(
                    select(t.card_link).where(t.card_link.c.id == row.id)
                ).first()
                if current is None:  # removed meanwhile
                    continue
                # No shortcut for an equal payload: `_store` checks the read's age first and
                # stores a newer one's start even when nothing shown changed (silently).
                card = _card_now(conn, row.card_id)
                if card is None:
                    continue
                holder = card.claim_holder if card.closed_at is None else None
                # Never counted public: the merge request's read does not say so (§11.4).
                _store(
                    conn, project.id, row, current, dict(new), False, reader.via, holder,
                    read.observed_at,
                )  # fmt: skip
    return reads


def _card_now(conn: Connection, card_id: str) -> Any | None:
    """The card's closure and holder as they are now, read under the project lock: the
    forge read ran without it, and the card may have closed or changed hands meanwhile."""
    return conn.execute(
        select(t.card.c.closed_at, t.card.c.claim_holder).where(t.card.c.id == card_id)
    ).first()


def _store(
    conn: Connection,
    project_id: str,
    row: Any,
    current: Any,
    new: dict[str, Any],
    public: bool,
    via: str | None,
    holder: int | None,
    read_at: datetime | None = None,
) -> None:
    """Store one link's observation; `link_observed` when what it shows changed (§8.2),
    read by everyone and waking only `holder` (the card's current one, `None` on a closed
    card) when the change is one that wakes. `current` is the row read under the project's
    lock. The order: a read that started before the stored one (`read_at`, kept as `READ_AT`)
    is older and stores nothing and emits nothing; a newer one is stored, its start with it,
    and emits only when what it shows changed. So an equal newer read still moves `READ_AT`
    on, and a slower read that started between two equal ones can never turn the observation
    back (`merged` to `open`), as the probe's own cache keeps the newer read (`probe._put`)."""
    from maity_hub.events import emit

    if read_at is not None:
        new = {**new, READ_AT: _read_mark(read_at)}
        if _older(new, current.observed):
            return
    conn.execute(update(t.card_link).where(t.card_link.c.id == row.id).values(observed=new))
    old_shown, new_shown = _shown(current.observed, row.kind), _shown(new, row.kind) or {}
    if old_shown == new_shown:
        return
    audience = ["all"]
    if _wakes_holder(row.kind, current.observed, new_shown) and holder:
        from maity_hub.views import principal_id

        audience.append(f"member:{principal_id(conn, holder)}")
    emit(
        conn,
        project_id,
        "link_observed",
        audience,
        {
            "task_id": row.card_id,
            "link_id": row.id,
            "forge_url": row.url,
            "old": old_shown,
            "new": new_shown,
            # Whether the read itself found the repository public, and which source read it:
            # a page without sign-in counts a merge the read found public, whichever source
            # read it (§11.4).
            "public": public,
            "read_via": via,
        },
        subject=("task", row.card_id),
    )


def _observe_commits(engine: Engine, fg: forge.Forge, project: Any, rows: list[Any]) -> int:
    """The project's due commit links (§6.13): one composite read per distinct sha, through
    the probe's cache, so two cards linking one commit and all commits sharing the default
    branch's head cost one read each. A read dropped as a whole (a spent budget, no answer)
    goes to the caller with every observation kept as it was. Returns the shas read."""
    from maity_hub import probe  # the probe reads this module for its links
    from maity_hub.events import lock_project, transaction

    by_sha: dict[str, list[Any]] = {}
    for row in rows:
        by_sha.setdefault(sha_of(row), []).append(row)
    read_shas = 0
    for sha, linked in by_sha.items():
        if probe.share_used():
            break  # the source's share of the round is used: the rest stays due for the next
        read = probe.observe_commit(engine, fg, project, sha)
        read_shas += 1
        with transaction(engine) as conn:
            lock_project(conn, project.id)
            for row in linked:
                current = conn.execute(
                    select(t.card_link).where(t.card_link.c.id == row.id)
                ).first()
                if current is None:  # removed meanwhile
                    continue
                card = _card_now(conn, row.card_id)
                if card is None or card.closed_at is not None:
                    continue  # closed meanwhile: commit links are read on open cards only
                new = read.link()
                if new.get("ahead") is None and _ahead_known(current.observed) is not None:
                    new[AHEAD_KNOWN] = _ahead_known(current.observed)
                # No shortcut for an equal payload: `_store` checks the read's age first and
                # stores a newer one's start even when nothing shown changed (silently).
                # A commit link's events are not a merge the public page counts (§11.4).
                _store(
                    conn, project.id, row, current, new, False, fg.via, card.claim_holder,
                    read.observed_at,
                )  # fmt: skip
    return read_shas
