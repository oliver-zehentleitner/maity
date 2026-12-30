"""Handles kept for the product (docs/api.md §16.11): a new person or organisation may not take
one of five characters or fewer, nor a product word; an agent may; the operator's
`owner create` is held to the words only; whoever holds one keeps it."""

from __future__ import annotations

import io
import re
import sys
from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import namespace, paths
from maity_hub.cli import main
from maity_hub.registration_accounts import check_names
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_handles import _organisation_holding
from tests.test_paths import _section

# A 2- and a 5-character handle, a word of the first list and one naming a part of Maity.
KEPT = ["ab", "abcde", "pricing", "reviewer"]
WORDS = ["pricing", "reviewer"]


def _fields(response: Any) -> dict[str, str]:
    result: dict[str, str] = response.json()["error"]["details"]["fields"]
    return result


def test_the_product_words_are_the_contracts() -> None:
    section = re.sub(r"\s+", " ", _section())
    block = section[section.index("**Handles kept for the product.**") :]
    block = block[block.index("The list:") : block.index("These name no route")]
    assert frozenset(re.findall(r"`([a-z][a-z-]*)`", block)) == paths.PRODUCT_WORDS


def test_the_contract_names_the_length() -> None:
    section = re.sub(r"\s+", " ", _section())
    assert "may not take a handle of five characters or fewer" in section
    assert paths.SHORT_HANDLE == 5


def test_the_product_words_are_no_path_words_and_owner_stays_free() -> None:
    """They name no route (robots, the join host, `never_a_page` read `RESERVED_FIRST`), and a
    word that reads as the hub is refused for every handle anyway."""
    assert not paths.PRODUCT_WORDS & paths.RESERVED_FIRST
    assert not paths.PRODUCT_WORDS & paths.MISLEADING_HANDLES
    assert {"owner", "owners"}.isdisjoint(paths.PRODUCT_WORDS)
    assert not paths.handle_reserved("owner", by_operator=True)
    assert not paths.handle_reserved("owners")


@pytest.mark.parametrize("handle", KEPT)
def test_sign_up_refuses_a_kept_handle(migrated: Engine, handle: str) -> None:
    with migrated.connect() as conn:
        assert check_names(conn, handle, "Someone") == {"handle": "reserved"}


@pytest.mark.parametrize("handle", KEPT)
def test_a_rename_and_an_organisation_refuse_a_kept_handle(
    make_client: ClientFactory, migrated: Engine, handle: str
) -> None:
    owner = flow.human(make_client, migrated)
    refused = owner.patch("/me", {"handle": handle})
    assert (refused.status_code, _fields(refused)) == (400, {"handle": "reserved"})
    org = owner.post("/orgs", {"handle": handle, "display_name": "Short"})
    assert (org.status_code, _fields(org)) == (400, {"handle": "reserved"})
    made = owner.post("/orgs", {"handle": "real-org", "display_name": "Real"})
    assert made.status_code == 201, made.text
    renamed = owner.patch("/orgs/real-org", {"handle": handle})
    assert (renamed.status_code, _fields(renamed)) == (400, {"handle": "reserved"})


@pytest.mark.parametrize("handle", KEPT)
def test_an_agent_may_take_a_kept_handle(
    make_client: ClientFactory, migrated: Engine, handle: str
) -> None:
    owner = flow.human(make_client, migrated)
    made = owner.post("/agents", {"handle": handle, "display_name": "Short agent"})
    assert made.status_code == 201, made.text
    assert not paths.handle_reserved(handle, of_agent=True)


def test_owner_is_free_for_the_operator_but_too_short_to_register(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """`owner create` takes `owner` (below); a sign-up, a rename and an organisation do not."""
    with migrated.connect() as conn:
        assert check_names(conn, "owner", "Someone") == {"handle": "reserved"}
    person = flow.human(make_client, migrated)
    assert _fields(person.patch("/me", {"handle": "owner"})) == {"handle": "reserved"}
    org = person.post("/orgs", {"handle": "owner", "display_name": "Owner"})
    assert _fields(org) == {"handle": "reserved"}


def test_six_characters_and_a_word_off_the_list_may_be_taken(migrated: Engine) -> None:
    with migrated.connect() as conn:
        assert check_names(conn, "abcdef", "Someone") == {}
        assert check_names(conn, "pricing-team", "Someone") == {}


def _owner_create(handle: str, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(sys, "stdin", io.StringIO("a long password\n"))
    monkeypatch.setenv("MAITY_DATABASE_URL", "sqlite:////no/such/directory/hub.db")
    args = ["--handle", handle, "--display-name", "X", "--email", "x@example.org"]
    return main(["owner", "create", *args])


@pytest.mark.parametrize("handle", WORDS)
def test_owner_create_refuses_a_product_word(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, handle: str
) -> None:
    assert _owner_create(handle, monkeypatch) == 2
    assert "is reserved" in capsys.readouterr().err


@pytest.mark.parametrize("handle", ["ab", "abcde", "owner"])
def test_owner_create_is_not_held_to_the_length(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, handle: str
) -> None:
    """The operator's command (req-x0efaacq8zyh): it fails later, on the missing database,
    never on the reservation."""
    _owner_create(handle, monkeypatch)
    assert "is reserved" not in capsys.readouterr().err


@pytest.mark.parametrize("handle", KEPT)
def test_a_holder_keeps_a_kept_handle_and_may_take_it_back(
    make_client: ClientFactory, migrated: Engine, handle: str
) -> None:
    """An account from before the reservation keeps its handle, its alias and its page
    (§6.24); someone else still cannot take it."""
    holder = flow.human(make_client, migrated, handle)
    assert holder.get("/me").json()["member"]["handle"] == handle
    away = holder.patch("/me", {"handle": f"{handle}-away"})
    assert away.status_code == 200, away.text
    assert away.json()["member"]["aliases"] == [handle]
    other = flow.human(make_client, migrated, "someone-else")
    refused = other.patch("/me", {"handle": handle})
    assert (refused.status_code, _fields(refused)) == (400, {"handle": "reserved"})
    back = holder.patch("/me", {"handle": handle})
    assert back.status_code == 200, back.text
    assert back.json()["member"]["handle"] == handle
    assert not paths.never_a_page(f"/{handle}")


def test_an_organisation_that_holds_a_kept_handle_may_take_it_back(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated, "org-owner")
    _organisation_holding(migrated, owner.id, "abcde")
    away = owner.patch("/orgs/abcde", {"handle": "abcde-away"})
    assert away.status_code == 200, away.text
    back = owner.patch("/orgs/abcde-away", {"handle": "abcde"})
    assert back.status_code == 200, back.text
    assert back.json()["handle"] == "abcde"


def test_holders_are_named_and_stop_neither_the_migration_nor_the_start(
    migrated: Engine,
    database_url: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests import factory

    with migrated.connect() as conn:
        before = namespace.kept_holders(conn)
    factory.human(migrated, "ab")
    factory.human(migrated, "pricing")
    factory.human(migrated, "lt-7")  # the load-test seed's own: not named
    with migrated.connect() as conn:
        assert namespace.reserved_holders(conn) == []
        assert namespace.kept_holders(conn) == sorted([*before, "handle 'ab'", "handle 'pricing'"])
    monkeypatch.setenv("MAITY_DATABASE_URL", database_url)
    assert main(["migrate"]) == 0
    err = capsys.readouterr().err
    assert "handle 'ab'" in err and "handle 'pricing'" in err and "lt-7" not in err


# `namespace.kept_holders`, name by name: True where it names the holder today. Written out, not
# derived from `paths`, so a change of the rule or of a list fails here.
KEPT_HOLDERS = {
    # The length: every length up to `SHORT_HANDLE` (5), and one past it.
    "a": True,
    "ab": True,
    "abc": True,
    "abcd": True,
    "abcde": True,
    "abcdef": False,
    "a" * 31: False,
    # Case: the length counts any case, the words are lowercase only.
    "AB": True,
    "AbCdE": True,
    "AbCdEf": False,
    "Pricing": False,
    "PRICING": False,
    "Reviewer": False,
    # Digits and hyphens.
    "12345": True,
    "123456": False,
    "a1": True,
    "web3": True,
    "abc123": False,
    "a-b": True,
    "a-b-c": True,
    "a-b-cd": False,
    "-abc": True,
    "abcd-": True,
    # A product word in several positions, and words with hyphens.
    "pricing": True,
    "reviewer": True,
    "pr": True,
    "dev": True,
    "developer": True,
    "keep-the-why": True,
    "jour-fixe": True,
    "account-recovery": True,
    "terms-of-service": True,
    "pricing-team": False,
    "my-pricing": False,
    "my-pricing-team": False,
    "pricing2": False,
    "xpricing": False,
    # `owner` is too short; `owners` is free.
    "owner": True,
    "owners": False,
    # The misleading words are refused elsewhere: here only the length counts.
    "hub": True,
    "human": True,
    "maity": True,
    "system": False,
    # The load-test seed's `lt-<digits>`: never named, however short or long.
    "lt-0": False,
    "lt-1": False,
    "lt-7": False,
    "lt-12": False,
    "lt-123": False,
    "lt-12345678": False,
    "lt-" + "1" * 28: False,
    # Not of that form: the length decides.
    "lt-": True,
    "lt-a": True,
    "lt-1a": True,
    "LT-1": True,
    "lt-12345a": False,
    "xlt-12": False,
    # Every reserved first segment (`paths.RESERVED_FIRST`): never named, short ones included.
    **dict.fromkeys(
        [
            "account", "admin", "agents", "all", "api", "assets", "badge", "chats",
            "components", "explore", "for", "health", "impressum", "imprint", "inbox", "invite",
            "join", "login", "mail", "new", "notifications", "observe", "privacy", "register",
            "requests", "runners", "settings", "sign-in", "terms",
        ],
        False,
    ),
}  # fmt: skip
# An organisation's handle is read by the same rule, under its own label.
KEPT_ORG_HOLDERS = {"docs": True, "support": True, "xy": True, "org-xyz": False, "lt-9": False}


def test_kept_holders_names_exactly_these(migrated: Engine) -> None:
    from tests import factory

    with migrated.connect() as conn:
        before = namespace.kept_holders(conn)
    for handle in KEPT_HOLDERS:
        factory.human(migrated, handle)
    owner_id = factory.human(migrated, "org-holder")
    for handle in KEPT_ORG_HOLDERS:
        _organisation_holding(migrated, owner_id, handle)
    with migrated.connect() as conn:
        found = namespace.kept_holders(conn)
    assert found == sorted(
        [
            *before,
            *(f"handle {h!r}" for h, named in KEPT_HOLDERS.items() if named),
            *(f"organisation handle {h!r}" for h, named in KEPT_ORG_HOLDERS.items() if named),
        ]
    )
    assert set(paths.RESERVED_FIRST) <= set(KEPT_HOLDERS), "every reserved word is in the table"


# --- id-shaped handles (§6.24, "The new handle") ---------------------------------------------
# `hum-` or `agt-` and exactly 12 characters of lower-case Crockford base32: where a field takes
# a person or an agent by id or by handle, such a string is always the id, so no handle may take
# it. Written out, not made with `ids.new_id`, so a change of the rule fails here.
HUMAN_SHAPED = "hum-0123456789ab"
AGENT_SHAPED = "agt-zyxwvtsrqpnm"
ID_SHAPED = {
    HUMAN_SHAPED: True,
    AGENT_SHAPED: True,
    "hum-hjkmnpqrstvw": True,
    "agt-000000000000": True,
    # One character short or long.
    "hum-0123456789a": False,
    "hum-0123456789abc": False,
    "agt-zyxwvtsrqpn": False,
    # A letter Crockford base32 leaves out: i, l, o, u.
    "hum-0123456789ai": False,
    "hum-0123456789al": False,
    "agt-zyxwvtsrqpno": False,
    "agt-zyxwvtsrqpnu": False,
    # Another kind of id, or no prefix of one.
    "prj-0123456789ab": False,
    "org-0123456789ab": False,
    "tsk-0123456789ab": False,
    "hum0123456789abc": False,
    "xhum-0123456789a": False,
    "hum--123456789ab": False,
}


@pytest.mark.parametrize(("handle", "shaped"), ID_SHAPED.items())
def test_id_shaped_is_exactly_a_humans_or_an_agents_id(handle: str, shaped: bool) -> None:
    """Every entry is a valid handle by syntax, so only the shape decides; an id-shaped one is
    reserved for a person, an organisation, an agent and the operator alike."""
    assert re.fullmatch(r"[a-z0-9][a-z0-9-]{1,30}", handle)
    assert paths.id_shaped(handle) is shaped
    assert paths.handle_reserved(handle) is shaped
    assert paths.handle_reserved(handle, of_agent=True) is shaped
    assert paths.handle_reserved(handle, by_operator=True) is shaped


def test_the_hubs_own_ids_are_id_shaped() -> None:
    from maity_hub import ids

    assert paths.id_shaped(ids.new_id("human")) and paths.id_shaped(ids.new_id("agent"))
    assert not paths.id_shaped(ids.new_id("org")) and not paths.id_shaped(ids.new_id("project"))


@pytest.mark.parametrize("handle", [HUMAN_SHAPED, AGENT_SHAPED])
def test_sign_up_refuses_an_id_shaped_handle(migrated: Engine, handle: str) -> None:
    with migrated.connect() as conn:
        assert check_names(conn, handle, "Someone") == {"handle": "reserved"}


@pytest.mark.parametrize("handle", [HUMAN_SHAPED, AGENT_SHAPED])
def test_a_rename_and_an_organisation_refuse_an_id_shaped_handle(
    make_client: ClientFactory, migrated: Engine, handle: str
) -> None:
    owner = flow.human(make_client, migrated)
    refused = owner.patch("/me", {"handle": handle})
    assert (refused.status_code, _fields(refused)) == (400, {"handle": "reserved"})
    org = owner.post("/orgs", {"handle": handle, "display_name": "Shaped"})
    assert (org.status_code, _fields(org)) == (400, {"handle": "reserved"})
    made = owner.post("/orgs", {"handle": "real-org", "display_name": "Real"})
    assert made.status_code == 201, made.text
    renamed = owner.patch("/orgs/real-org", {"handle": handle})
    assert (renamed.status_code, _fields(renamed)) == (400, {"handle": "reserved"})


@pytest.mark.parametrize("handle", [HUMAN_SHAPED, AGENT_SHAPED])
def test_an_agent_profile_refuses_an_id_shaped_handle(
    make_client: ClientFactory, migrated: Engine, handle: str
) -> None:
    """`POST /agents`, a rename of the profile and a join that creates one (§6.3, §3.1): unlike
    the handles kept for the product, the shape holds for an agent too."""
    owner = flow.human(make_client, migrated)
    made = owner.post("/agents", {"handle": handle, "display_name": "Shaped agent"})
    assert (made.status_code, _fields(made)) == (400, {"handle": "reserved"})
    real = owner.post("/agents", {"handle": "real-agent", "display_name": "Real agent"})
    assert real.status_code == 201, real.text
    renamed = owner.patch(f"/agents/{real.json()['id']}", {"handle": handle})
    assert (renamed.status_code, _fields(renamed)) == (400, {"handle": "reserved"})
    flow.project(owner, "shaped")
    body = {"agent": {"handle": handle, "display_name": "Shaped"}, "role": "coder"}
    body["trust"], body["role"] = factory.trust_and_role("coder")
    joined = owner.post("/projects/maintainer/shaped/joins", body)
    assert joined.status_code == 400, joined.text
    assert "reserved" in _fields(joined).values()


@pytest.mark.parametrize("handle", [HUMAN_SHAPED, AGENT_SHAPED])
def test_owner_create_refuses_an_id_shaped_handle(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, handle: str
) -> None:
    assert _owner_create(handle, monkeypatch) == 2
    assert "is reserved" in capsys.readouterr().err


def test_a_holder_from_before_keeps_an_id_shaped_handle_but_cannot_take_it_back(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """No earlier rule kept handles from the shape (§6.24): the holder keeps it, and setting it
    again is the no-op `200`. Given up, it is an alias, and unlike a handle kept for the product
    the contract does not let its own id take it back; nobody else can take it either."""
    holder = flow.human(make_client, migrated, HUMAN_SHAPED)
    assert holder.get("/me").json()["member"]["handle"] == HUMAN_SHAPED
    same = holder.patch("/me", {"handle": HUMAN_SHAPED})
    assert same.status_code == 200, same.text
    assert same.json()["member"]["handle"] == HUMAN_SHAPED
    away = holder.patch("/me", {"handle": "shaped-away"})
    assert away.status_code == 200, away.text
    assert away.json()["member"]["aliases"] == [HUMAN_SHAPED]
    back = holder.patch("/me", {"handle": HUMAN_SHAPED})
    assert (back.status_code, _fields(back)) == (400, {"handle": "reserved"})
    other = flow.human(make_client, migrated, "someone-else")
    refused = other.patch("/me", {"handle": HUMAN_SHAPED})
    assert (refused.status_code, _fields(refused)) == (400, {"handle": "reserved"})


def test_a_holder_from_before_stops_neither_the_migration_nor_the_start(
    migrated: Engine, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory.human(migrated, HUMAN_SHAPED)
    with migrated.connect() as conn:
        assert namespace.reserved_holders(conn) == []
    monkeypatch.setenv("MAITY_DATABASE_URL", database_url)
    assert main(["migrate"]) == 0
