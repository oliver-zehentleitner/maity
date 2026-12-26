"""The load test's accounts (hub/context/replicas.md cac80c88): `maity-hub loadtest seed` and
`maity-hub loadtest purge`, run where the hub runs, against the hub's own database.

Every account is named `lt-<n>` and has `NO_PASSWORD` for a password hash. A person or an
organisation may not take that handle (`paths.handle_reserved`); this seed writes the rows itself
and does not ask that check. `purge` still asks for the name and the marker together: an account
made before the reservation may be called `lt-7`, and its hash is never the seed's marker. Each
account is a human with its own project `lt-<n>/load` and two agents in it, signed in: the output
holds a session cookie per human and a signing key per agent, which is what `loadtest/run.js` reads.
A human has no mail address, so nothing the run does can send a mail.

Directly in the database, not through the API: the API's limits on logins and on agents per human
are what the run measures, and seeding through it would have to lift them. The rows are the ones
the routes write, through the same helpers where there are any.

A hub is seeded only when the operator names it: `LOADTEST_CONFIRMED_TEST_SYSTEM` names the host of
`MAITY_PUBLIC_URL`; for a host under `maity.team`, which may be production, only
`LOADTEST_CONFIRMED_PRODUCTION` does. Both are comma separated lists, as `loadtest/run.js` reads the
same variables, so one setting serves the seed and the run.

`purge` deletes every row of those accounts, in every table, in one transaction: the humans, their
projects and agents, and every row that refers to them by a foreign key, followed until nothing new
turns up, plus the few tables that name an account without one (`BY_VALUE`). It is refused when an
account is not the seed's alone, so that nothing of anyone else's goes with it.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import Connection, Engine, insert, select

from maity_hub import (
    avatars,
    clock,
    handle_register,
    handles,
    namespace,
    paths,
    policy,
    row_purge,
    rules,
    setup_cards,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.auth import credentials, sessions, verifiers
from maity_hub.ids import new_id

PREFIX = "lt-"
SLUG = "load"
AGENTS_PER_HUMAN = 2
PRODUCTION = "maity.team"
# Not a scrypt hash: `passwords.verify_password` answers False for it, so no one signs in with it,
# and no real account has it, so it marks the seed's accounts for `purge`. A deleted account has
# its own marker (`account_deletion.NO_PASSWORD`, "deleted"), so `purge` never takes one of those.
NO_PASSWORD = "loadtest"


HOST = re.compile(r"(?:[a-z0-9-]+\.)*[a-z0-9-]+")


def named(confirmed: str | None) -> set[str]:
    """The hosts of a comma separated confirmation; empty entries are none."""
    return {host.strip() for host in (confirmed or "").split(",") if host.strip()}


def refusal(public_url: str, test_system: str | None, production: str | None) -> str | None:
    """Why this hub is not seeded, or None. The host is the one of the hub's own public URL, so
    the name the operator gives is checked against where the command runs."""
    host = (urlsplit(public_url).hostname or "").lower()
    if not host:
        return "MAITY_PUBLIC_URL names no host"
    # The host as `loadtest/target.js` takes it: labels of letters, digits and `-`, no trailing
    # dot. `maity.team.` is production too, and would otherwise pass as a test system's name.
    if not HOST.fullmatch(host):
        return f"{host} is not a plain host name"
    if host == PRODUCTION or host.endswith(f".{PRODUCTION}"):
        if host not in named(production):
            return f"{host} may be production: LOADTEST_CONFIRMED_PRODUCTION does not name it"
        return None
    if host not in named(test_system):
        return f"LOADTEST_CONFIRMED_TEST_SYSTEM does not name {host}"
    return None


def first_free(engine: Engine) -> int:
    """The next number after every `lt-<n>` handle, so a second seed adds accounts."""
    with engine.connect() as conn:
        taken = conn.execute(select(t.human.c.handle).where(t.human.c.handle.like(f"{PREFIX}%")))
        numbers = (h.removeprefix(PREFIX) for (h,) in taken)
        return 1 + max((int(n) for n in numbers if n.isdigit()), default=-1)


def seed_one(engine: Engine, n: int) -> dict[str, Any]:
    """One human `lt-<n>` with its project and agents, in one transaction; what `run.js` needs."""
    handle = f"{PREFIX}{n}"
    now = clock.now()
    with engine.begin() as conn:
        human_id = new_id("human")
        handles.lock(conn, handles.HUMANS, handle)
        conn.execute(
            insert(t.human).values(
                id=human_id,
                handle=handle,
                display_name=f"Load test {n}",
                password_hash=NO_PASSWORD,
                created_at=now,
            )
        )
        write_guard.make_row(conn, human_id)
        if not handle_register.claim(conn, handle, handle_register.HUMAN, human_id):
            raise RuntimeError(f"the handle {handle} is taken")
        project_id = new_id("project")
        conn.execute(
            insert(t.project).values(
                id=project_id,
                **namespace.owner_values(human_id),
                slug=SLUG,
                name="Load test",
                state="build",
                state_changed_at=now,
                keep_the_why=False,
                setup=setup_cards.stored(setup_cards.parse(None, False)),
                public_page="off",
                **policy.columns(policy.filled("hierarchical", human_id)),
                settings={"release_checklist": []},
                rules_version=1,
                rules_text_digest=rules.text_digest(),
                created_at=now,
            )
        )
        conn.execute(
            insert(t.membership).values(
                project_id=project_id,
                human_id=human_id,
                trust="owner",
                role="coder",
                role_base="coder",
                areas=["/"],
                capabilities=[],
                joined_at=now,
                joined_seq=0,
            )
        )
        agents = []
        for k in range(AGENTS_PER_HUMAN):
            agent_id = new_id("agent")
            conn.execute(
                insert(t.agent_profile).values(
                    id=agent_id,
                    owner_id=human_id,
                    handle=f"agent-{k}",
                    display_name=f"Load test {n} agent {k}",
                    created_at=now,
                )
            )
            avatars.store_generated(conn, agent_id)
            result = conn.execute(
                insert(t.membership).values(
                    project_id=project_id,
                    agent_id=agent_id,
                    trust="member",
                    role="coder",
                    role_base="coder",
                    areas=["/"],
                    capabilities=[],
                    joined_at=now,
                    joined_seq=0,
                )
            )
            key = result.inserted_primary_key
            assert key is not None
            membership_id = int(key[0])
            credential_id = new_id("credential")
            _, verifier = credentials.issue(credential_id)
            conn.execute(
                insert(t.credential).values(
                    id=credential_id,
                    agent_id=agent_id,
                    instance=f"lt{k}a",
                    verifier=verifiers.stored("credential", credential_id, verifier),
                    created_at=now,
                )
            )
            conn.execute(
                insert(t.instance_attachment).values(
                    credential_id=credential_id,
                    membership_id=membership_id,
                    instance=f"lt{k}a",
                    attached_at=now,
                )
            )
            session_id = new_id("session")
            conn.execute(
                insert(t.agent_session).values(
                    id=session_id,
                    credential_id=credential_id,
                    harness="k6",
                    started_at=now,
                    last_seen_at=now,
                    live=True,
                )
            )
            conn.execute(
                insert(t.agent_session_project).values(
                    session_id=session_id, membership_id=membership_id, acknowledged_seq=0
                )
            )
            agents.append(
                {"agent_id": agent_id, "credential_id": credential_id, "verifier": verifier}
            )
        cookie, _, _ = sessions.create(
            conn, human_id, method="password", address="192.0.2.1", user_agent="k6"
        )
    return {"handle": handle, "owner": handle, "slug": SLUG, "session": cookie, "agents": agents}


def seed(engine: Engine, humans: int, out: Path) -> int:
    """Seed `humans` accounts and write them to `out`, a new file only its owner reads. What an
    interrupted seed made is written too: still usable, and still found by the prefix."""
    start = first_free(engine)
    descriptor = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    made: list[dict[str, Any]] = []
    try:
        for n in range(humans):
            made.append(seed_one(engine, start + n))
    finally:
        with os.fdopen(descriptor, "w") as file:
            json.dump(made, file)
    return len(made)


# ----- purge -----------------------------------------------------------------------------------

# What the seed's accounts are; every row that refers to one of these goes with them.
ANCHORS = ("human", "project", "agent_profile", "membership")
# Tables that name an account without a foreign key: the column, and whose ids it holds.
BY_VALUE = (
    ("handle_register", "owner_id", ("human", "agent_profile")),
    ("handle_change", "subject_id", ("human", "agent_profile")),
    ("avatar_image", "owner_id", ("human", "agent_profile")),
    ("public_page", "target_id", ("human", "project", "agent_profile")),
    ("idempotency_key", "caller", ("human", "agent_profile", "credential")),
    ("request_nonce", "credential_id", ("credential",)),
)


# The walk and the deletion are `row_purge`'s, shared with the end of an unconfirmed account.
Doomed = row_purge.Doomed
Refused = row_purge.Refused  # `purge` would touch something the seed did not make
delete_all = row_purge.delete_all
_key = row_purge.key_of
_select_in = row_purge.select_in
WHO = "a load test account"  # how a refusal names the seed's accounts


def find(conn: Connection) -> Doomed:
    """Every row that belongs to the `lt-<n>` accounts: the humans the seed made (the handle and
    `NO_PASSWORD`; an account made before the reservation may be called `lt-7`, and a real account
    always has a hash), their projects and agents,
    the memberships in those projects, and, following every foreign key, each row that refers to
    one of them, until nothing new turns up. Refused when an account is not the seed's alone: a
    membership across the line in either direction, an organisation, or a row that refers to an
    account and also to someone else's."""
    humans = {
        str(id_)
        for id_, handle in conn.execute(
            select(t.human.c.id, t.human.c.handle).where(
                t.human.c.handle.like(f"{PREFIX}%"), t.human.c.password_hash == NO_PASSWORD
            )
        )
        if paths.LOADTEST_HANDLE.fullmatch(handle)  # the handles reserved for the seed (§16.11)
    }
    projects = set(
        conn.execute(select(t.project.c.id).where(t.project.c.owner_id.in_(humans))).scalars()
        if humans
        else []
    )
    agents = set(
        conn.execute(
            select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id.in_(humans))
        ).scalars()
        if humans
        else []
    )
    memberships: set[int] = set()
    for row in _select_in(conn, t.membership, t.membership.c.project_id, projects):
        if not (row.human_id in humans or row.agent_id in agents):
            raise Refused(f"project {row.project_id} has a member that is not a load test account")
        memberships.add(int(row.id))
    for column, mine in ((t.membership.c.human_id, humans), (t.membership.c.agent_id, agents)):
        for row in _select_in(conn, t.membership, column, mine):
            if row.project_id not in projects:
                raise Refused(f"a load test account is a member of project {row.project_id}")
    if _select_in(conn, t.org_member, t.org_member.c.human_id, humans):
        raise Refused("a load test account is a member of an organisation")
    doomed = Doomed(
        {
            "human": {(h,) for h in humans},
            "project": {(p,) for p in projects},
            "agent_profile": {(a,) for a in agents},
            "membership": {(m,) for m in memberships},
        }
    )
    row_purge.follow(conn, doomed, ANCHORS, WHO)
    row_purge.by_value(conn, doomed, BY_VALUE)
    names = {row.handle for row in _select_in(conn, t.human, t.human.c.id, doomed.ids("human"))}
    locks = _select_in(conn, t.handle_lock, t.handle_lock.c.handle, names)
    doomed.rows.setdefault("handle_lock", set()).update(
        _key(t.handle_lock, row) for row in locks if row.scope == handles.HUMANS
    )
    return doomed


def purge(engine: Engine, *, change: bool) -> dict[str, int]:
    """Find, and with `change` delete, every row of the `lt-<n>` accounts in one transaction;
    the count per table either way."""
    with engine.begin() as conn:
        doomed = find(conn)
        if change:
            delete_all(conn, doomed)
    return doomed.count()
