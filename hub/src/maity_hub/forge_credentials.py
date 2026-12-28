"""A human's forge write credentials (docs/api.md §11.8): the store.

A credential is the owner's own, of no project: a token that can push and open or merge pull
requests on GitHub or on a GitLab host the operator listed. The hub checks it with the forge
before it is stored (`check`, with no connection held), seals it with `MAITY_SECRET_KEY` under
`field(id)` and never answers it again: not in an answer, an event, a record, a log line or
the export. The owner's assignments to agents, the defaults and the resolution are
`maity_hub.forge_identity`, on top of this store; the runner's pickup is not built yet
(§11.8, "The runner is the broker").

The hub refuses no token type the forge accepts: what the check found is `token_type`,
`scopes` and `expires_at`, for the owner to read (the owner's answer 2).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, delete, func, insert, select, update

from maity_hub import clock, forge, gitlab, ids, principal_locks, secretbox
from maity_hub import tables as t
from maity_hub.errors import invalid
from maity_hub.notifications import records
from maity_hub.plain_text import plain

GITHUB, GITLAB = "github", "gitlab"
GITHUB_HOST = "github.com"
KIND = "token"  # `ssh_key` is reserved and not taken (§11.8)
SOURCE = "write_credential"  # `forge_access_changed`'s `source` (§11.8, §18.1)
# The limits of §1.7.
LIVE_MAX = 50
NAME_MAX = 80
MEMO_MAX = 2000
REPOSITORIES_MAX = 50
TOKEN_MAX = 255
# GitHub names a token's kind by its prefix: `github_pat_` a fine-grained one, `ghp_` a
# classic personal one. Anything else (an OAuth or App token) is `unknown`, and taken.
FINE_GRAINED, CLASSIC = "github_pat_", "ghp_"
GITLAB_TYPES = {
    "personal": "gitlab_personal",
    "project": "gitlab_project",
    "group": "gitlab_group",
}
# `GitHub-Authentication-Token-Expiration`: `2027-03-01 00:00:00 UTC`, or with an offset.
_GITHUB_EXPIRY = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}) ([0-9]{2}:[0-9]{2}:[0-9]{2}) (UTC|[+-][0-9]{4})"
)


def field(credential_id: str) -> str:
    """The associated data a credential's token is sealed under: bound to the row, so a
    sealed value copied to another credential does not open there."""
    return f"forge_credential:{credential_id}"


# --- what is sent ----------------------------------------------------------------------------


def well_formed_token(token: str) -> None:
    """Printable ASCII without spaces (`!` to `~`), as GitHub and GitLab issue tokens: anything
    else is `invalid`, `token: malformed`, before anything is sent anywhere. A line break in a
    header value is never sent."""
    if not token or len(token) > TOKEN_MAX or not all("!" <= char <= "~" for char in token):
        raise invalid({"token": "malformed"}, "the token is printable ASCII without spaces")


def checked_name(name: str) -> str:
    """One line of plain text (§1.7.1), 1 to 80 code points."""
    if not 1 <= len(name) <= NAME_MAX:
        raise invalid({"name": "length"}, f"a credential's name is 1 to {NAME_MAX} characters")
    if not plain(name):
        raise invalid({"name": "control_character"}, "a credential's name is plain text")
    return name


def checked_memo(memo: str | None) -> str | None:
    """Plain text with line feeds (§1.7.1), at most 2000 code points, or null."""
    if memo is None:
        return None
    if len(memo) > MEMO_MAX:
        raise invalid({"memo": "length"}, f"a memo is at most {MEMO_MAX} characters")
    if not plain(memo, keep="\n"):
        raise invalid({"memo": "control_character"}, "a memo is plain text with line feeds")
    return memo


def checked_place(
    forge_name: str, host: str, hosts: tuple[tuple[str, str], ...]
) -> tuple[str, str]:
    """`github` with `github.com`, or `gitlab` with a host the operator's list names with kind
    `gitlab` (§11.8, §16.14). A host listed with another kind, or `github.com` for GitLab, is
    `forge_mismatch`; any other host `host_not_listed`."""
    if forge_name not in (GITHUB, GITLAB):
        raise invalid({"forge": "unknown_forge"}, "the forge is github or gitlab")
    lowered = host.lower() if host.isascii() else ""
    listed = dict(hosts)
    if forge_name == GITHUB:
        if lowered == GITHUB_HOST:
            return GITHUB, GITHUB_HOST
        reason = "forge_mismatch" if lowered in listed else forge.HOST_NOT_LISTED
        raise invalid({"host": reason}, "a GitHub credential is for github.com")
    if forge.dns_host(lowered) and gitlab.listed(lowered, hosts):
        return GITLAB, lowered
    known = lowered == GITHUB_HOST or lowered in listed
    reason = "forge_mismatch" if known else forge.HOST_NOT_LISTED
    raise invalid({"host": reason}, "a GitLab credential is for a host the operator lists")


def checked_repositories(repositories: list[str] | None, host: str) -> list[str] | None:
    """Null, every repository; or 1 to 50 repository URLs on the credential's host, each
    stored as a project's creation stores one (§6.1). One sent twice is stored once."""
    if repositories is None:
        return None
    if not repositories:
        raise invalid({"repositories": "empty"}, "a list of repositories names one at least")
    if len(repositories) > REPOSITORIES_MAX:
        raise invalid({"repositories": "too_many"}, f"at most {REPOSITORIES_MAX} repositories")
    stored: list[str] = []
    for index, url in enumerate(repositories):
        try:
            one = forge.stored_repository_url(url)
        except forge.RepositoryURLError:
            raise invalid(
                {f"repositories.{index}": "not_a_repository_url"}, "not a repository URL"
            ) from None
        if one.split("/")[2] != host:
            raise invalid(
                {f"repositories.{index}": "other_host"}, "a repository on the credential's host"
            )
        if one not in stored:
            stored.append(one)
    return stored


# --- the check with the forge (no connection held) -------------------------------------------


@dataclass(frozen=True)
class Checked:
    """What the forge said of a token at its check: stored with it, read by the owner."""

    token_type: str
    login: str
    scopes: list[str] | None
    expires_at: datetime | None

    def status(self, now: datetime) -> str:
        """`expired` once `expires_at` has passed, else `active` (§11.8)."""
        return status_at("active", self.expires_at, now)


def status_at(stored: str, expires_at: datetime | None, now: datetime) -> str:
    """The status as it reads at `now` (§11.8): a stored `active` reads `expired` once
    `expires_at` has passed, as nothing rewrites the row when it does; any other stored status
    (`rejected`, `expired`) reads as stored."""
    if stored == "active" and expires_at is not None and expires_at <= now:
        return "expired"
    return stored


def rejected() -> Exception:
    return invalid({"token": "rejected"}, "the forge refused the token")


def check(forge_name: str, host: str, token: str, hosts: tuple[tuple[str, str], ...]) -> Checked:
    """Ask the forge about `token`, with the token and on its API host alone (§11.8, §11.1):
    GitHub `GET /user` with the scopes and the expiry from the answer's headers; GitLab the
    token's own reads (`gitlab.read_credential`). `invalid` (`token: rejected`) when the forge
    refuses the token; `forge.ForgeUnavailableError` when it does not answer, is rate limited,
    or answers in a shape the hub does not read. Makes a forge read: no connection is held."""
    if forge_name == GITHUB:
        return _check_github(token)
    try:
        read = gitlab.read_credential(host, token, hosts)
    except gitlab.TokenRefusedError:
        raise rejected() from None
    if not read.active:
        raise rejected()
    expires_at = (
        datetime(read.expires_at.year, read.expires_at.month, read.expires_at.day, tzinfo=UTC)
        if read.expires_at is not None
        else None
    )
    return Checked(
        token_type=GITLAB_TYPES.get(read.kind, "unknown"),
        login=read.login,
        scopes=list(read.scopes),
        expires_at=expires_at,
    )


def _check_github(token: str) -> Checked:
    headers: dict[str, str] = {}
    try:
        user = forge.request(
            "/user",
            authorization=f"Bearer {token}",
            source=forge.source_of(token),
            headers_into=headers,
        )
    except forge.ForgeUnavailableError as error:
        if error.status in (401, 403) and not error.rate_limited:
            raise rejected() from None
        raise
    login = user.get("login") if isinstance(user, dict) else None
    if not isinstance(login, str) or not login:
        raise forge.ForgeUnavailableError("the forge answered a user of no shape")
    said = headers.get("x-oauth-scopes")
    scopes = None if said is None else [s.strip() for s in said.split(",") if s.strip()]
    if token.startswith(FINE_GRAINED):
        token_type = "github_fine_grained"
    elif token.startswith(CLASSIC):
        token_type = "github_classic"
    else:
        token_type = "unknown"
    return Checked(
        token_type=token_type,
        login=login,
        scopes=scopes,
        expires_at=_github_expiry(headers.get("github-authentication-token-expiration")),
    )


def _github_expiry(value: str | None) -> datetime | None:
    """The header's time in UTC; None when GitHub sends none (a token without an end). A
    value the hub does not read is no answer, never "does not expire"."""
    if value is None:
        return None
    found = _GITHUB_EXPIRY.fullmatch(value.strip())
    if found is None:
        raise forge.ForgeUnavailableError("the forge answered an expiry of no shape")
    day, time, zone = found.groups()
    try:
        moment = datetime.fromisoformat(f"{day}T{time}")
    except ValueError:
        raise forge.ForgeUnavailableError("the forge answered an expiry of no shape") from None
    if zone != "UTC":
        sign = 1 if zone[0] == "+" else -1
        moment -= sign * timedelta(hours=int(zone[1:3]), minutes=int(zone[3:5]))
    return moment.replace(tzinfo=UTC)


# --- the store -------------------------------------------------------------------------------


def _live(conn: Connection, human_id: str) -> list[Any]:
    c = t.forge_credential.c
    return list(
        conn.execute(
            select(t.forge_credential).where(c.human_id == human_id).order_by(c.created_at, c.id)
        ).all()
    )


def require_free_name(conn: Connection, human_id: str, name: str, but: str | None = None) -> None:
    """A name is unique among the owner's credentials after case folding (§11.8)."""
    folded = name.casefold()
    for row in _live(conn, human_id):
        if row.id != but and row.name.casefold() == folded:
            raise invalid({"name": "taken"}, "you have a credential of that name")


def require_room(conn: Connection, human_id: str) -> None:
    """At most 50 credentials per owner (§1.7)."""
    count = conn.execute(
        select(func.count())
        .select_from(t.forge_credential)
        .where(t.forge_credential.c.human_id == human_id)
    ).scalar_one()
    if count >= LIVE_MAX:
        raise invalid({"credentials": "too_many"}, f"at most {LIVE_MAX} credentials")


def own(conn: Connection, human_id: str, credential_id: str) -> Any | None:
    """The owner's credential by its id; None for another human's, a deleted one or an id
    that cannot be one."""
    if not ids.has_shape("forge_credential", credential_id):
        return None
    c = t.forge_credential.c
    return conn.execute(
        select(t.forge_credential).where(c.id == credential_id, c.human_id == human_id)
    ).first()


def _row(conn: Connection, credential_id: str) -> Any:
    """The credential just written in this transaction."""
    return conn.execute(
        select(t.forge_credential).where(t.forge_credential.c.id == credential_id)
    ).one()


def _changed(conn: Connection, row: Any, change: str, **extra: Any) -> None:
    """The owner's record of a change (§11.8, §18.1): the credential by id and name, the
    login; never a token or a memo."""
    records.write(
        conn,
        row.human_id,
        "forge_access_changed",
        {
            "forge": row.forge,
            "source": SOURCE,
            "change": change,
            "credential": {"id": row.id, "name": row.name},
            "login": row.login,
            **extra,
        },
    )


def _token_columns(key: bytes, credential_id: str, token: str, found: Checked) -> dict[str, Any]:
    now = clock.now()
    return {
        "token_sealed": secretbox.seal(key, field(credential_id), token.encode()),
        "generation": uuid.uuid4().hex,
        "token_type": found.token_type,
        "login": found.login,
        "scopes": found.scopes,
        "expires_at": found.expires_at,
        "status": found.status(now),
        "set_at": now,
        "checked_at": now,
    }


def create(
    conn: Connection,
    key: bytes,
    human_id: str,
    *,
    name: str,
    memo: str | None,
    forge_name: str,
    host: str,
    repositories: list[str] | None,
    token: str,
    found: Checked,
) -> Any:
    """Store a checked credential, under the owner's lock: the name and the count are read
    again there, as the check took its time without one."""
    principal_locks.lock_human(conn, human_id)
    require_room(conn, human_id)
    require_free_name(conn, human_id, name)
    credential_id = ids.new_id("forge_credential")
    columns = _token_columns(key, credential_id, token, found)
    conn.execute(
        insert(t.forge_credential).values(
            id=credential_id,
            human_id=human_id,
            name=name,
            memo=memo,
            forge=forge_name,
            host=host,
            kind=KIND,
            repositories=repositories,
            created_at=columns["set_at"],
            **columns,
        )
    )
    row = _row(conn, credential_id)
    _changed(conn, row, "credential_created")
    return row


def replace_token(
    conn: Connection, key: bytes, human_id: str, credential_id: str, token: str, found: Checked
) -> tuple[Any, str] | None:
    """Store a checked token in place of the credential's, with a new `generation` and
    `set_at` and the status the check gave (a `rejected` one is active again). The row and the
    login before; None when the credential went meanwhile."""
    principal_locks.lock_human(conn, human_id)
    before = own(conn, human_id, credential_id)
    if before is None:
        return None
    conn.execute(
        update(t.forge_credential)
        .where(t.forge_credential.c.id == credential_id)
        .values(_token_columns(key, credential_id, token, found))
    )
    row = _row(conn, credential_id)
    _changed(conn, row, "token_replaced")
    return row, before.login


def change(conn: Connection, row: Any, values: dict[str, Any]) -> Any:
    """Change the name, the memo or the repositories of the owner's `row`, read under their
    lock. Only a change of `repositories` writes a record (§11.8): a rename or a memo none."""
    if not values:
        return row
    conn.execute(update(t.forge_credential).where(t.forge_credential.c.id == row.id).values(values))
    after = _row(conn, row.id)
    if "repositories" in values:
        _changed(conn, after, "repositories_changed", repositories=after.repositories)
    return after


def record_rejected(conn: Connection, credential_id: str) -> None:
    """The owner's record of a token the daily check found refused (§11.8): `token_rejected`,
    which is no notification (§18.1)."""
    _changed(conn, _row(conn, credential_id), "token_rejected")


def remove(conn: Connection, human_id: str, credential_id: str) -> bool:
    """Delete the owner's credential, its token, its assignments and its defaults with it
    (§11.8); False when there is none."""
    from maity_hub import forge_identity  # it reads this store

    principal_locks.lock_human(conn, human_id)
    row = own(conn, human_id, credential_id)
    if row is None:
        return False
    forge_identity.forget_credential(conn, row.id)
    conn.execute(delete(t.forge_credential).where(t.forge_credential.c.id == row.id))
    _changed(conn, row, "credential_deleted")
    return True


# --- what is answered ------------------------------------------------------------------------


def view(
    row: Any,
    *,
    login_before: str | None = None,
    uses: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """The credential as §11.8 shows it to its owner: everything but the token, its status as
    it reads now. `login_before` is the login a replaced token had, for the `login_changed`
    warning on that one answer; `uses` its `assignments` and `defaults`
    (`forge_identity.uses_of`), none for a credential just created."""
    warnings = []
    if row.token_type == "github_classic":
        warnings.append("all_repositories")
    if login_before is not None and login_before != row.login:
        warnings.append("login_changed")
    return {
        "id": row.id,
        "name": row.name,
        "memo": row.memo,
        "forge": row.forge,
        "host": row.host,
        "kind": row.kind,
        "token_type": row.token_type,
        "login": row.login,
        "scopes": row.scopes,
        "expires_at": clock.rfc3339_or_none(row.expires_at),
        "repositories": row.repositories,
        "status": status_at(row.status, row.expires_at, clock.now()),
        "warnings": warnings,
        "checked_at": clock.rfc3339(row.checked_at),
        "set_at": clock.rfc3339(row.set_at),
        "created_at": clock.rfc3339(row.created_at),
        # The owner's assignments and defaults that name it (§11.8).
        "assignments": (uses or {}).get("assignments", []),
        "defaults": (uses or {}).get("defaults", []),
    }


def shown(conn: Connection, row: Any, *, login_before: str | None = None) -> dict[str, Any]:
    """`view` with the credential's assignments and defaults read."""
    from maity_hub import forge_identity  # it reads this store

    uses = forge_identity.uses_of(conn, row.human_id).get(row.id)
    return view(row, login_before=login_before, uses=uses)


def views(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The owner's credentials, oldest first, each with its assignments and defaults."""
    from maity_hub import forge_identity  # it reads this store

    uses = forge_identity.uses_of(conn, human_id)
    return [view(row, uses=uses.get(row.id)) for row in _live(conn, human_id)]
