"""docs/api.md §2.3 "Own approvals", §6.4: who stands as a signer, path by path, as the hub
decides it today (tsk-w8392v1ykd9h). Three paths read the standing: the record a review result
gets when it is stored (`signer_when_posted`), a human of the project (`_human_of_the_project`)
and an own agent (`_own_agent`); `_current_row` is the membership an `approve` must still come
from, and `cards.pr_names_card` the tie that lets a result named by its pull request alone
count (`_review_approvers`). Each pin states the outcome the code gives now, so that a change
in how these are written can neither add a signer nor take one away."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update

from maity_hub import cards, clock, own_approvals
from maity_hub import tables as t
from tests import factory

# (trust, role, role_base): the standings a membership can hold. A project role is its own
# name on a built-in base, and only the base gives scopes.
STANDINGS: dict[str, tuple[str, str, str]] = {
    "trust-owner": ("owner", "coder", "coder"),
    "trust-owner-proxy": ("owner", "proxy", "proxy"),
    "trust-admin": ("admin", "coder", "coder"),
    "reviewer": ("member", "reviewer", "reviewer"),
    "tester": ("member", "tester", "tester"),
    "own-role-on-reviewer": ("member", "auditor", "reviewer"),
    "own-role-on-tester": ("member", "checker", "tester"),
    "coder": ("member", "coder", "coder"),
    "own-role-on-coder": ("member", "builder", "coder"),
    "guest-reviewer": ("guest", "reviewer", "reviewer"),
}

# Whether each standing signs, for a human and for an agent. Trust `owner` gives a human every
# scope, a proxy role included; an agent with trust `owner` signs through the trust's
# governance scopes, which a proxy role does not get. Trust `admin` signs through the same.
SIGNS: dict[str, dict[str, bool]] = {
    "trust-owner": {"human": True, "agent": True},
    "trust-owner-proxy": {"human": True, "agent": False},
    "trust-admin": {"human": True, "agent": True},
    "reviewer": {"human": True, "agent": True},
    "tester": {"human": True, "agent": True},
    "own-role-on-reviewer": {"human": True, "agent": True},
    "own-role-on-tester": {"human": True, "agent": True},
    "coder": {"human": False, "agent": False},
    "own-role-on-coder": {"human": False, "agent": False},
    "guest-reviewer": {"human": False, "agent": False},
}

# The membership states other than an active, free row: removed as the hub removes (no
# longer active, with the date), a removal date on a row still marked active, active NULL
# without a removal date (the schema allows only TRUE or NULL, `active_true_or_null`), and
# isolated.
GONE: dict[str, dict[str, Any]] = {
    "removed": {"active": None, "removed_at": factory.at("2026-11-20T10:00:00Z")},
    "removal-date-only": {"removed_at": factory.at("2026-11-20T10:00:00Z")},
    "active-null": {"active": None},
    "isolated": {"isolated_since": factory.at("2026-11-21T10:00:00Z")},
}
SIGNERS = ["trust-owner", "reviewer", "tester"]


class Setup:
    """A project, a human member who owns the agents (trust `member`, coder) and the rows each
    test makes."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.project_id = factory.project(engine)
        self.boss = factory.human(engine, "boss")
        factory.membership(engine, self.project_id, "member", human_id=self.boss)

    def project(self, conn: Any) -> Any:
        return conn.execute(select(t.project).where(t.project.c.id == self.project_id)).one()

    def member(self, kind: str, standing: str) -> tuple[str, int]:
        """A member of `kind` with `standing`: its id and its membership row."""
        trust, role, base = STANDINGS[standing]
        if kind == "human":
            principal = factory.human(self.engine)
            row = factory.membership(self.engine, self.project_id, "coder", human_id=principal)
        else:
            made = factory.agent(self.engine, self.project_id, self.boss, "coder")
            principal, row = made.agent_id, made.membership_id
        self.set_row(row, trust=trust, role=role, role_base=base)
        return principal, row

    def set_row(self, row: int, **values: Any) -> None:
        with self.engine.begin() as conn:
            conn.execute(update(t.membership).where(t.membership.c.id == row).values(**values))

    def signer_when_posted(self, row: int, bridged: bool = False) -> bool:
        with self.engine.connect() as conn:
            membership = conn.execute(select(t.membership).where(t.membership.c.id == row)).one()
            return own_approvals.signer_when_posted(conn, self.project(conn), membership, bridged)

    def human_of_the_project(self, human_id: str) -> bool:
        with self.engine.connect() as conn:
            return own_approvals._human_of_the_project(conn, self.project(conn), human_id)

    def own_agent(self, agent_id: str) -> bool:
        with self.engine.connect() as conn:
            return own_approvals._own_agent(conn, self.project(conn), agent_id, set())

    def current_row(self, principal: str) -> int | None:
        with self.engine.connect() as conn:
            return own_approvals._current_row(conn, self.project(conn), principal)


@pytest.fixture
def setup(migrated: Engine) -> Setup:
    return Setup(migrated)


# --- signer_when_posted: the record on a stored review result -------------------------------


@pytest.mark.parametrize("kind", ["human", "agent"])
@pytest.mark.parametrize("standing", list(STANDINGS))
def test_signer_when_posted_signs_by_trust_and_role_base(
    setup: Setup, kind: str, standing: str
) -> None:
    _, row = setup.member(kind, standing)
    assert setup.signer_when_posted(row) is SIGNS[standing][kind]


@pytest.mark.parametrize("kind", ["human", "agent"])
@pytest.mark.parametrize("gone", list(GONE))
@pytest.mark.parametrize("standing", SIGNERS)
def test_signer_when_posted_refuses_a_removed_inactive_or_isolated_row(
    setup: Setup, kind: str, gone: str, standing: str
) -> None:
    _, row = setup.member(kind, standing)
    assert setup.signer_when_posted(row) is True
    setup.set_row(row, **GONE[gone])
    assert setup.signer_when_posted(row) is False


@pytest.mark.parametrize("kind", ["human", "agent"])
def test_signer_when_posted_refuses_a_result_sent_through_a_bridge(setup: Setup, kind: str) -> None:
    _, row = setup.member(kind, "reviewer")
    assert setup.signer_when_posted(row, bridged=True) is False


# --- _human_of_the_project: a human's approve, signature or own move ------------------------


@pytest.mark.parametrize("standing", list(STANDINGS))
def test_a_human_of_the_project_signs_by_trust_and_role_base(setup: Setup, standing: str) -> None:
    human_id, _ = setup.member("human", standing)
    assert setup.human_of_the_project(human_id) is SIGNS[standing]["human"]


@pytest.mark.parametrize("gone", list(GONE))
@pytest.mark.parametrize("standing", SIGNERS)
def test_a_human_of_the_project_with_a_removed_inactive_or_isolated_row_does_not_sign(
    setup: Setup, gone: str, standing: str
) -> None:
    human_id, row = setup.member("human", standing)
    assert setup.human_of_the_project(human_id) is True
    setup.set_row(row, **GONE[gone])
    assert setup.human_of_the_project(human_id) is False


def test_a_human_of_the_project_is_read_by_its_human_id_only(setup: Setup) -> None:
    """An agent's id names no human of the project, whatever the agent's standing."""
    agent_id, _ = setup.member("agent", "reviewer")
    assert setup.human_of_the_project(agent_id) is False


# --- _own_agent: an agent's approve ---------------------------------------------------------


@pytest.mark.parametrize("standing", list(STANDINGS))
def test_an_own_agent_signs_by_trust_and_role_base(setup: Setup, standing: str) -> None:
    agent_id, _ = setup.member("agent", standing)
    assert setup.own_agent(agent_id) is SIGNS[standing]["agent"]


@pytest.mark.parametrize("gone", list(GONE))
@pytest.mark.parametrize("standing", SIGNERS)
def test_an_own_agent_with_a_removed_inactive_or_isolated_row_does_not_sign(
    setup: Setup, gone: str, standing: str
) -> None:
    agent_id, row = setup.member("agent", standing)
    assert setup.own_agent(agent_id) is True
    setup.set_row(row, **GONE[gone])
    assert setup.own_agent(agent_id) is False


def test_an_own_agent_is_read_by_its_agent_id_only(setup: Setup) -> None:
    """A human's id names no own agent, whatever the human's standing."""
    human_id, _ = setup.member("human", "reviewer")
    assert setup.own_agent(human_id) is False


# --- _current_row: the membership an approve must still come from ---------------------------


# Isolation does not move the current row: an isolated member's approve is refused by the
# standing (above), not here.
CURRENT_AFTER = {
    "removed": False,
    "removal-date-only": False,
    "active-null": False,
    "isolated": True,
}


@pytest.mark.parametrize("kind", ["human", "agent"])
@pytest.mark.parametrize("gone", list(GONE))
def test_the_current_row_is_the_active_unremoved_row_isolated_or_not(
    setup: Setup, kind: str, gone: str
) -> None:
    principal, row = setup.member(kind, "coder")
    assert setup.current_row(principal) == row
    setup.set_row(row, **GONE[gone])
    assert setup.current_row(principal) == (row if CURRENT_AFTER[gone] else None)


@pytest.mark.parametrize("kind", ["human", "agent"])
def test_the_current_row_is_a_rejoins_new_row(setup: Setup, kind: str) -> None:
    principal, row = setup.member(kind, "reviewer")
    setup.set_row(row, **GONE["removed"])
    column = "human_id" if kind == "human" else "agent_id"
    later = factory.membership(setup.engine, setup.project_id, "reviewer", **{column: principal})
    assert setup.current_row(principal) == later


# --- the pull request's tie to the card (`_review_approvers`) -------------------------------


def _observed(engine: Engine, project_id: str, number: int, data: dict[str, Any]) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(t.forge_observation).values(
                project_id=project_id,
                kind="pr",
                ref=str(number),
                observed_at=clock.now(),
                data=data,
            )
        )


@pytest.mark.parametrize(
    ("data", "names"),
    [
        (None, False),  # no stored read of the pull request
        ({"number": 7, "found": True}, False),  # a read from before the hub kept card ids
        ({"number": 7, "found": True, "card_ids": "CARD"}, False),  # not a list
        ({"number": 7, "found": True, "card_ids": ["tsk-000000000000"]}, False),  # another card
        ({"number": 7, "found": True, "card_ids": ["card"]}, True),  # this card, lower case
        ({"number": 7, "found": True, "card_ids": ["CARD"]}, False),  # stored upper case
    ],
)
def test_the_pull_request_counts_as_the_cards_only_where_the_forge_names_it(
    migrated: Engine, data: dict[str, Any] | None, names: bool
) -> None:
    project_id = factory.project(migrated)
    owner = factory.membership(migrated, project_id, "owner", human_id=factory.human(migrated))
    card_id = factory.card(migrated, project_id, owner)
    spelled = {"card": card_id.lower(), "CARD": card_id.upper()}
    if data is not None:
        ids = data.get("card_ids")
        if isinstance(ids, list):
            data = {**data, "card_ids": [spelled.get(i, i) for i in ids]}
        elif isinstance(ids, str):
            data = {**data, "card_ids": card_id}  # the card's id, but as text, not a list
        _observed(migrated, project_id, 7, data)
    with migrated.connect() as conn:
        card = conn.execute(select(t.card).where(t.card.c.id == card_id)).one()
        assert cards.pr_names_card(conn, card, 7) is names
        assert cards.pr_names_card(conn, card, 8) is False  # another pull request
