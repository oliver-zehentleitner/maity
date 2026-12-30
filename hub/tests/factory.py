"""Rows for tests: humans, projects, memberships, agents with credentials."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Protocol

import sqlalchemy as sa
from sqlalchemy import Connection, Engine, delete, insert, inspect, select, update

from maity_hub import avatars, clock, handle_register, namespace, write_guard
from maity_hub import tables as t
from maity_hub.auth import credentials
from maity_hub.auth.passwords import hash_password
from maity_hub.events import newest_seq
from maity_hub.ids import new_id

PASSWORD = "correct horse battery staple"
_HASH = hash_password(PASSWORD)  # scrypt is slow on purpose; hash once per run
SIGN_IN_DOMAIN = "sign-in.example"
_ADDRESS_FIELDS = ("address", "address_normalized", "address_status", "verified_at")


@contextmanager
def sign_in_address(engine: Engine, human_id: str) -> Iterator[str]:
    """The address a password login takes (docs/api.md §2.1). An account without one gets
    `<id>@sign-in.example`, verified, for the length of the block; afterwards its settings
    are as before, so a test of the address itself still starts from none."""
    settings = t.notification_settings
    with engine.begin() as conn:
        row = conn.execute(select(settings).where(settings.c.human_id == human_id)).first()
    if row is not None and row.address and row.address_status in ("verified", "disabled"):
        yield row.address
        return
    address = f"{human_id}@{SIGN_IN_DOMAIN}".lower()
    lent = {
        "address": address,
        "address_normalized": address,
        "address_status": "verified",
        "verified_at": clock.now(),
    }
    with engine.begin() as conn:
        if row is None:
            conn.execute(
                insert(settings).values(
                    human_id=human_id, preferences={}, epoch=0, hard_failures=0,
                    updated_at=clock.now(), **lent,
                )
            )  # fmt: skip
        else:
            conn.execute(update(settings).where(settings.c.human_id == human_id).values(**lent))
    try:
        yield address
    finally:
        with engine.begin() as conn:
            if row is None:
                conn.execute(delete(settings).where(settings.c.human_id == human_id))
            else:
                before = {name: getattr(row, name) for name in _ADDRESS_FIELDS}
                conn.execute(
                    update(settings).where(settings.c.human_id == human_id).values(**before)
                )


def earlier_admin(engine: Engine) -> str:
    """A human made a day before everyone else: the instance admin (§16), so that the human
    under test may remove its own verified address, which the admin may not (§18.4)."""
    admin_id = human(engine, "first-admin")
    with engine.begin() as conn:
        conn.execute(
            update(t.human)
            .where(t.human.c.id == admin_id)
            .values(created_at=clock.now() - timedelta(days=1))
        )
    return admin_id


def login(
    client: Any,
    human_id: str,
    password: str = PASSWORD,
    headers: dict[str, str] | None = None,
    engine: Engine | None = None,
    **body: Any,
) -> Any:
    """`POST /auth/login` for `human_id` with its sign-in address (above), on `engine`, or on
    the database of the client's app; `body` adds fields such as `next`. A client that talks to
    a hub over HTTP has no app, so its caller passes the engine."""
    engine = engine if engine is not None else client.app.state.engine
    with sign_in_address(engine, human_id) as address:
        return client.post(
            "/api/v1/auth/login",
            json={"email": address, "password": password, **body},
            headers=headers,
        )


def login_handle(
    client: Any,
    handle: str,
    password: str = PASSWORD,
    headers: dict[str, str] | None = None,
    **body: Any,
) -> Any:
    """`login` for the human whose current handle is `handle`; for no such human, an address
    of no account."""
    engine: Engine = client.app.state.engine
    with engine.begin() as conn:
        human_id = conn.execute(select(t.human.c.id).where(t.human.c.handle == handle)).scalar()
    if not isinstance(human_id, str):
        address = f"{handle}@{SIGN_IN_DOMAIN}"
        return client.post(
            "/api/v1/auth/login",
            json={"email": address, "password": password, **body},
            headers=headers,
        )
    return login(client, human_id, password, headers, **body)


def human(engine: Engine, handle: str | None = None) -> str:
    """A human row. `maintainer` is the one `project` may have made already as the namespace
    owner (§6.25): asked for again, it is that human."""
    human_id = new_id("human")
    registered = _has_register(engine)  # not inside the transaction: SQLite has one writer
    lockable = inspect(engine).has_table("account_lock")  # from 0076 on
    with engine.begin() as conn:
        if handle == "maintainer":
            found = conn.execute(select(t.human.c.id).where(t.human.c.handle == handle)).scalar()
            if isinstance(found, str):
                return found
        conn.execute(
            insert(t.human).values(
                id=human_id,
                handle=handle or human_id,
                display_name=f"Human {handle or human_id}",
                password_hash=_HASH,
                created_at=clock.now(),
            )
        )
        if lockable:
            write_guard.make_row(conn, human_id)
        if registered:
            handle_register.claim(conn, handle or human_id, handle_register.HUMAN, human_id)
    return human_id


def _has_register(engine: Engine) -> bool:
    """Whether the database is at a revision with the handle register (§6.26)."""
    return inspect(engine).has_table("handle_register")


def _owner_shaped(engine: Engine) -> bool:
    """Whether the database is at a revision where a project's owner may be an organisation."""
    return any(c["name"] == "owner_human_id" for c in inspect(engine).get_columns("project"))


def _namespaced(engine: Engine) -> bool:
    """Whether the database is at a revision with the project namespace (§6.25)."""
    return any(c["name"] == "owner_id" for c in inspect(engine).get_columns("project"))


def _has_setup(engine: Engine) -> bool:
    """Whether the database is at a revision with `project.setup` (§6.21)."""
    return any(c["name"] == "setup" for c in inspect(engine).get_columns("project"))


def _maintainer(engine: Engine) -> str:
    with engine.begin() as conn:
        found = conn.execute(select(t.human.c.id).where(t.human.c.handle == "maintainer")).scalar()
    return found if isinstance(found, str) else human(engine, "maintainer")


def project(
    engine: Engine, slug: str | None = None, conn: Connection | None = None, **values: Any
) -> str:
    """A project row. Its namespace owner (§6.25) is `owner_id` when given, else the human
    `maintainer`, made here when missing: the owner `tests/flow.py` creates projects with,
    so that a test's paths are `/projects/maintainer/<slug>` either way. With `conn`, the row
    is inserted in that open transaction (a race test's side) instead of one of its own."""
    project_id = new_id("project")
    if "owner_id" not in values and _namespaced(engine):
        values = {**values, "owner_id": _maintainer(engine)}
    if "owner_id" in values and _owner_shaped(engine):  # §6.26: the owner's kind columns too
        values = {**values, **namespace.owner_values(values["owner_id"])}
    row: dict[str, Any] = {
        "id": project_id,
        "slug": slug or project_id,
        "name": f"Project {slug or project_id}",
        "state": "build",
        "state_changed_at": clock.now(),
        "keep_the_why": False,
        "policy_preset": "hierarchical",
        "claim_policy": "self-claim",
        "done_authority": "reviewer",
        "contract_arbiter": "trust:admin",
        "tag_authority": "human",
        "steward_writes": "cards_only",
        "lease_seconds": 7200,
        "settings": {"release_checklist": []},
        "rules_version": 1,
        "created_at": clock.now(),
    }
    if _has_setup(engine):
        row["setup"] = {
            "keep_the_why_init": False,
            "keep_the_why_badge": False,
            "keep_the_why_ci": False,
            "keep_the_why_dashboard": False,
            "dashboard_path": None,
            "maity_badge": False,
            "cards": [],
        }
    if conn is not None:
        conn.execute(insert(t.project).values({**row, **values}))
        return project_id
    with engine.begin() as own:
        own.execute(insert(t.project).values({**row, **values}))
    return project_id


# The single role's names, as most tests still say them, to trust × role (§2.3); a role
# of the new model passes through with trust `member`, unless `trust` is given.
SINGLE_ROLE = {
    "owner": ("owner", "coder"),
    "admin": ("admin", "coder"),
    "proxy": ("admin", "proxy"),
    "reviewer": ("member", "reviewer"),
    "member": ("member", "coder"),
    "guest": ("guest", "coder"),
}


def rules_project(**overrides: Any) -> SimpleNamespace:
    """A stand-in project row for `rules.generate` without a database: every column the
    rules read, `settings` included, as a project row always has it (§6.1, §6.9)."""
    fields: dict[str, Any] = {
        "name": "p", "rules_version": 1, "state": "build", "state_note": None,
        "released_at": None, "policy_preset": "x", "claim_policy": "x", "done_authority": "x",
        "tag_authority": "x", "steward_writes": "x", "lease_seconds": 60,
        "keep_the_why": False, "rules_markdown": None, "roles": None, "settings": None,
        "review_approvals": 0,
    }  # fmt: skip
    fields.update(overrides)
    return SimpleNamespace(**fields)


def trust_and_role(role: str, trust: str | None = None) -> tuple[str, str]:
    if trust is not None:
        return trust, role
    return SINGLE_ROLE.get(role, ("member", role))


def membership(
    engine: Engine, project_id: str, role: str = "owner", trust: str | None = None, **principal: Any
) -> int:
    values: dict[str, Any] = {"role": role}  # before 0067, the single role (§2.3)
    columns = {c["name"] for c in inspect(engine).get_columns("membership")}
    if "trust" in columns:
        values["trust"], values["role"] = trust_and_role(role, trust)
    if "role_base" in columns:  # since 0112: a built-in role is its own base
        values["role_base"] = values["role"]
    with engine.begin() as conn:
        if "joined_seq" in columns:  # since 20261112190000: the project's newest seq then
            values["joined_seq"] = newest_seq(conn, project_id)
        result = conn.execute(
            insert(t.membership).values(
                project_id=project_id,
                areas=["/"],
                capabilities=[],
                joined_at=clock.now(),
                **values,
                **principal,
            )
        )
        key = result.inserted_primary_key
        assert key is not None
        return int(key[0])


class Credentialed(Protocol):
    """Anything that holds a credential: an agent here, a paired runner elsewhere."""

    @property
    def credential_id(self) -> str: ...

    @property
    def value(self) -> str: ...


@dataclass(frozen=True)
class Agent:
    agent_id: str
    owner_id: str
    membership_id: int
    credential_id: str
    value: str  # the credential, as the exchange would return it
    verifier: str
    session_id: str | None
    instance: str = "wle2"


def agent(
    engine: Engine,
    project_id: str,
    owner_id: str,
    role: str = "member",
    *,
    trust: str | None = None,
    with_session: bool = True,
    instance: str = "wle2",
    picture: bool = True,  # False on a database from before the generated picture (§6.10)
) -> Agent:
    agent_id = new_id("agent")
    with engine.begin() as conn:
        conn.execute(
            insert(t.agent_profile).values(
                id=agent_id,
                owner_id=owner_id,
                handle=agent_id,
                display_name=f"Agent {agent_id}",
                created_at=clock.now(),
            )
        )
        if picture:
            avatars.store_generated(conn, agent_id)
    membership_id = membership(engine, project_id, role, trust, agent_id=agent_id)
    credential_id = new_id("credential")
    value, verifier = credentials.issue(credential_id)
    session_id = new_id("session") if with_session else None
    attached = _has_attachments(engine)  # not inside the transaction: SQLite has one writer
    session = {
        "id": session_id,
        "credential_id": credential_id,
        "harness": "Claude Code",
        "model": "claude-opus-5-5",
        "started_at": clock.now(),
        "last_seen_at": clock.now(),
        "live": True,
    }
    with engine.begin() as conn:
        if attached:
            conn.execute(
                insert(t.credential).values(
                    id=credential_id,
                    agent_id=agent_id,
                    instance=instance,
                    verifier=verifier,
                    created_at=clock.now(),
                )
            )
            conn.execute(
                insert(t.instance_attachment).values(
                    credential_id=credential_id,
                    membership_id=membership_id,
                    instance=instance,
                    attached_at=clock.now(),
                )
            )
            if session_id:
                conn.execute(insert(t.agent_session).values(**session))
                conn.execute(
                    insert(t.agent_session_project).values(
                        session_id=session_id, membership_id=membership_id, acknowledged_seq=0
                    )
                )
        else:  # below 20261121120000_inst_attach: the instance sat in one membership
            conn.execute(
                insert(_OLD_CREDENTIAL).values(
                    id=credential_id,
                    membership_id=membership_id,
                    instance=instance,
                    verifier=verifier,
                    created_at=clock.now(),
                )
            )
            if session_id:
                conn.execute(
                    insert(_OLD_SESSION).values(
                        **session, membership_id=membership_id, acknowledged_seq=0
                    )
                )
    return Agent(
        agent_id, owner_id, membership_id, credential_id, value, verifier, session_id, instance
    )


# `credential` and `agent_session` as they were before 20261121120000_inst_attach, for a
# database a migration test holds below it.
_OLD_CREDENTIAL = sa.table(
    "credential",
    sa.column("id"),
    sa.column("membership_id"),
    sa.column("instance"),
    sa.column("verifier"),
    sa.column("created_at"),
)
_OLD_SESSION = sa.table(
    "agent_session",
    sa.column("id"),
    sa.column("credential_id"),
    sa.column("membership_id"),
    sa.column("harness"),
    sa.column("model"),
    sa.column("started_at"),
    sa.column("last_seen_at"),
    sa.column("acknowledged_seq"),
    sa.column("live"),
)


def _has_attachments(engine: Engine) -> bool:
    """Whether the database is at a revision with `instance_attachment` (§6.17)."""
    return inspect(engine).has_table("instance_attachment")


def attach(
    engine: Engine,
    agent: Any,
    project_id: str,
    role: str = "member",
    *,
    trust: str | None = None,
    attached_at: datetime | None = None,
) -> int:
    """Attach `agent`'s instance (an `Agent` here or a `flow.Agent`) to `project_id` as well
    (§6.17, "One instance in several projects"): a membership of the same profile there (the
    one it has, if any), its attachment and, for the live session, a position row at 0.
    Returns the membership id."""
    agent_id = agent.agent_id if isinstance(agent, Agent) else agent.id
    with engine.begin() as conn:
        found = conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id,
                t.membership.c.agent_id == agent_id,
                t.membership.c.active.is_(True),
            )
        ).scalar()
    membership_id = (
        int(found)
        if found is not None
        else membership(engine, project_id, role, trust, agent_id=agent_id)
    )
    with engine.begin() as conn:
        conn.execute(
            insert(t.instance_attachment).values(
                credential_id=agent.credential_id,
                membership_id=membership_id,
                instance=agent.instance,
                attached_at=attached_at or clock.now(),
            )
        )
        live = conn.execute(
            select(t.agent_session.c.id).where(
                t.agent_session.c.credential_id == agent.credential_id,
                t.agent_session.c.live.is_(True),
            )
        ).scalar()
        if live is not None:
            conn.execute(
                insert(t.agent_session_project).values(
                    session_id=live, membership_id=membership_id, acknowledged_seq=0
                )
            )
    return membership_id


def card(engine: Engine, project_id: str, created_by: int, **values: Any) -> str:
    card_id = new_id("task")
    row: dict[str, Any] = {
        "id": card_id,
        "project_id": project_id,
        "kind": "task",
        "title": "A card",
        "status": "open",
        "created_by": created_by,
        "created_at": clock.now(),
        "updated_at": clock.now(),
    }
    with engine.begin() as conn:
        conn.execute(insert(t.card).values({**row, **values}))
    return card_id


def at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)
