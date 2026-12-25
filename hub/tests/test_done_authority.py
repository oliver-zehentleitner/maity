"""docs/api.md §6.4: who holds the done authority under each `done_authority`, as every place
that reads it decides: the scope a refusal names, who may move a card to done, which
substitute never takes a `review` card, who a `task_merged` wakes by role, and which
authorities a merge narrows to one reviewer. The expected tables are written out here, so a
change to any of those places shows as a failure."""

from __future__ import annotations

from itertools import product
from types import SimpleNamespace
from typing import Any

import pytest

from maity_hub import cards, cover, events, review_wake, takeovers
from maity_hub.scopes import ROLES, TRUSTS, counts_as, has_scope, in_admin_team

AUTHORITIES = ("holder", "reviewer", "tester", "reviewer_and_tester", "admin", "unknown")
DONE_SCOPES = ("tasks:review", "tasks:test", "tasks:admin")

# The scope a `forbidden` names when the caller has no done authority.
REFUSAL_SCOPE = {
    "holder": "tasks:write",
    "reviewer": "tasks:review",
    "tester": "tasks:test",
    "reviewer_and_tester": "tasks:review",
    "admin": "tasks:admin",
    "unknown": "tasks:write",
}
# Any one of these scopes holds the authority; `holder` is the holder's alone.
HOLDING_SCOPES: dict[str, tuple[str, ...]] = {
    "holder": (),
    "reviewer": ("tasks:review",),
    "tester": ("tasks:test",),
    "reviewer_and_tester": ("tasks:review", "tasks:test"),
    "admin": ("tasks:admin",),
    "unknown": ("tasks:admin",),
}
# The scopes that keep a substitute from taking over a `review` card.
COVER_SCOPES: dict[str, tuple[str, ...]] = {**HOLDING_SCOPES, "unknown": ()}
# The built-in roles a `task_merged` wakes by role; `admin` wakes the admin team instead.
MERGE_ROLES: dict[str, tuple[str, ...]] = {
    "reviewer": ("reviewer",),
    "tester": ("tester",),
    "reviewer_and_tester": ("reviewer", "tester"),
    "unknown": (),
}


def _mine(authority: str, scopes: tuple[str, ...], kind: str = "human") -> Any:
    return SimpleNamespace(
        id=7,
        kind=kind,
        bridged=False,
        project=SimpleNamespace(done_authority=authority),
        may=lambda scope: scope in scopes,
    )


def _scope_sets() -> list[tuple[str, ...]]:
    return [
        tuple(s for s, on in zip(DONE_SCOPES, picks, strict=True) if on)
        for picks in product((False, True), repeat=len(DONE_SCOPES))
    ]


@pytest.mark.parametrize("authority", AUTHORITIES)
def test_the_refusal_names_one_scope_per_authority(authority: str) -> None:
    assert cards.authority_scope(_mine(authority, ())) == REFUSAL_SCOPE[authority]


@pytest.mark.parametrize("authority", AUTHORITIES)
@pytest.mark.parametrize("held", [True, False])
def test_who_moves_a_card_to_done(authority: str, held: bool) -> None:
    card = SimpleNamespace(claim_holder=7 if held else 8, claim_instance=None)
    for scopes in _scope_sets():
        mine = _mine(authority, scopes)
        if authority == "holder":
            expected = held
        else:
            expected = any(s in scopes for s in HOLDING_SCOPES[authority])
        assert cards.has_done_authority(None, mine, card) is expected, (authority, scopes)  # type: ignore[arg-type]


@pytest.mark.parametrize("authority", AUTHORITIES)
def test_an_outside_agent_holds_no_done_authority_by_role(
    authority: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cards, "outside_caller", lambda _conn, _mine: True)
    card = SimpleNamespace(claim_holder=8, claim_instance=None)
    mine = _mine(authority, DONE_SCOPES, kind="agent")
    expected = authority in ("admin", "unknown")  # tasks:admin, which an outsider may hold
    assert cards.has_done_authority(None, mine, card) is expected  # type: ignore[arg-type]


@pytest.mark.parametrize("authority", AUTHORITIES)
def test_a_substitute_with_the_done_authority_never_takes_a_review_card(
    authority: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(takeovers, "open_on", lambda _conn, _card_id: None)
    project = SimpleNamespace(done_authority=authority)
    for trust, role, agent in product(TRUSTS, ROLES, (None, "agt-x")):
        sub = SimpleNamespace(trust=trust, role_base=role, agent_id=agent)
        kind = "agent" if agent else "human"
        for status in ("review", "in_progress"):
            card = SimpleNamespace(id="tsk-x", status=status)
            blocked = status == "review" and any(
                has_scope(trust, role, kind, s) for s in COVER_SCOPES[authority]
            )
            taken = cover.may_take_card(None, project, card, sub)  # type: ignore[arg-type]
            assert taken is not blocked, (authority, trust, role, kind, status)


@pytest.mark.parametrize(
    "authority", ["holder", "reviewer", "tester", "reviewer_and_tester", "unknown"]
)
def test_a_merge_wakes_the_done_authority_by_role(authority: str) -> None:
    principal = "agt-me"
    for trust, role, outside, named in product(
        TRUSTS, (*ROLES, "red-team", "purple-team", "blue-team"), (False, True), (False, True)
    ):
        row = SimpleNamespace(
            payload={"done_authority": authority, "closed": False},
            audience=[f"member:{principal}"] if named else [],
            wakes=None,
            wake_target=None,
        )
        membership = SimpleNamespace(
            trust=trust, role=role, role_base=counts_as(role), agent_id=principal
        )
        if authority == "holder":
            expected = named
        else:
            expected = (
                not outside
                and trust != "guest"
                and counts_as(counts_as(role)) in MERGE_ROLES[authority]
            )
        woken = events._merge_wakes(row, membership, principal, None, outside)
        assert woken is expected, (authority, trust, role, outside, named)


def test_a_merge_under_admin_wakes_the_admin_team() -> None:
    for trust, role, outside in product(TRUSTS, ROLES, (False, True)):
        row = SimpleNamespace(
            payload={"done_authority": "admin"}, audience=[], wakes=None, wake_target=None
        )
        membership = SimpleNamespace(trust=trust, role=role, role_base=role, agent_id="agt-me")
        woken = events._merge_wakes(row, membership, "agt-me", None, outside)
        assert woken is in_admin_team(trust, role), (trust, role, outside)


def test_a_merge_narrows_the_authorities_that_review() -> None:
    assert review_wake.NARROWED_AUTHORITIES == ("reviewer", "reviewer_and_tester")
