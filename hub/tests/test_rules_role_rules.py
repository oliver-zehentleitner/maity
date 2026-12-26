"""Role rules: the hub's built-in quality items and the rule lines a project sets per role
(docs/api.md §6.1 "Role rules", §6.9 "The built-in quality items"; tsk-ebvf65axtwes,
tsk-5hwqyew1ghf6)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import rules
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory

BASE = "/projects/maintainer/maity"
SET = {
    "coder": {"subagent_per_card": True},
    "reviewer": {"subagent_per_card": True, "checklist": ["a test fails without it", "changelog"]},
    "tester": {"checklist": ["run the e2e suite against the head"]},
}
HEADING = "## Rules for your role"
OPENING = {
    "coder": "In every change, make sure:",
    "reviewer": "In every review, check:",
    "tester": "In every test, check:",
}
# The contract's table (§6.9 "The built-in quality items"), in its order: key, roles, text.
CONTRACT_ITEMS = [
    ("no_duplication", ("coder", "reviewer"),
     "no logic is duplicated: existing helpers are searched for and reused, and equal logic "
     "is merged"),
    ("card_scope", ("coder", "reviewer"),
     "the change does only what the card asks: no speculative extension, no dead leftovers"),
    ("fix_has_test", ("coder", "reviewer", "tester"),
     "pure logic is testable, and every fix has a test that fails without it"),
    ("module_style", ("coder", "reviewer"),
     "names and structure follow what the module already does"),
    ("bounded_load", ("coder", "reviewer", "tester"),
     "no load grows with history or with open tabs"),
    ("decision_context", ("coder", "reviewer"),
     "each decision has its `context/` entry in the same pull request"),
    ("catalog_texts", ("coder", "reviewer", "tester"),
     "user-facing texts are in the catalog, none hard-coded"),
]  # fmt: skip


def _items(role: str, off: tuple[str, ...] = ()) -> str:
    """The built-in item lines `role` reads, each under its opening, without the keys `off`."""
    return "".join(
        f"- {OPENING[role]} {text}\n"
        for key, roles, text in CONTRACT_ITEMS
        if role in roles and key not in off
    )


def _project(**overrides: object) -> SimpleNamespace:
    return factory.rules_project(
        **{
            "keep_the_why": True,
            "rules_markdown": "owner text",
            "settings": {"role_rules": SET},
            **overrides,
        }
    )


def _section(text: str) -> str:
    """The role lines' section, up to the owner's text."""
    return text[text.index(HEADING) : text.index("## From the owner")]


def test_each_role_reads_its_own_lines_after_the_naming_line() -> None:
    """In the contract's order (§6.9): the subagent line, the reviewer's narrowing, the
    built-in items, then the project's checklist, items and checklist under one opening."""
    coder = rules.generate(_project(), "member", "coder", "x")
    assert coder.index("## Naming members") < coder.index(HEADING)
    assert coder.index(HEADING) < coder.index("## From the owner")
    assert _section(coder) == f"{HEADING}\n\n{rules.SUBAGENT}\n\n{_items('coder')}\n"
    reviewer = _section(rules.generate(_project(), "member", "reviewer", "x"))
    assert reviewer == (
        f"{HEADING}\n\n{rules.SUBAGENT}\n\n{rules.SUBAGENT_REVIEW}\n\n{_items('reviewer')}"
        "- In every review, check: a test fails without it\n"
        "- In every review, check: changelog\n\n"
    )
    tester = _section(rules.generate(_project(), "member", "tester", "x"))
    assert tester == (
        f"{HEADING}\n\n{_items('tester')}"
        "- In every test, check: run the e2e suite against the head\n\n"
    )


@pytest.mark.parametrize(
    "stored",
    [None, {}, {"role_rules": {}}, {"role_rules": {"coder": {}}},
     {"role_rules": {"coder": {"subagent_per_card": False, "builtin_off": [], "checklist": []},
                     "tester": {"checklist": []}}}],
)  # fmt: skip
def test_every_item_is_on_by_default(stored: Any) -> None:
    """§6.1: an absent `role_rules`, or a value that sets nothing, reads as every built-in item
    on for each role and nothing added."""
    project = _project(settings=stored)
    for role, count in (("coder", 7), ("reviewer", 7), ("tester", 3)):
        section = _section(rules.generate(project, "member", role, "x"))
        assert section == f"{HEADING}\n\n{_items(role)}\n"
        assert section.count(f"- {OPENING[role]} ") == count


def test_the_items_are_the_contracts() -> None:
    """Keys, roles, texts and order as §6.9's table has them; the keys are stable."""
    assert [
        (key, tuple(roles), text) for key, (roles, text) in rules.BUILTIN_ITEMS.items()
    ] == CONTRACT_ITEMS
    assert _items("coder").startswith(
        "- In every change, make sure: no logic is duplicated: existing helpers"
    )


def test_builtin_off_switches_off_exactly_the_keys_it_names() -> None:
    off = ("decision_context", "no_duplication")
    project = _project(settings={"role_rules": {
        "coder": {"builtin_off": list(off)},
        "tester": {"builtin_off": ["bounded_load"], "checklist": ["e2e"]},
    }})  # fmt: skip
    coder = _section(rules.generate(project, "member", "coder", "x"))
    assert coder == f"{HEADING}\n\n{_items('coder', off)}\n"
    assert "no logic is duplicated" not in coder and "`context/` entry" not in coder
    tester = _section(rules.generate(project, "member", "tester", "x"))
    assert (
        tester
        == f"{HEADING}\n\n{_items('tester', ('bounded_load',))}- In every test, check: e2e\n\n"
    )
    # A role the value does not name reads every item.
    reviewer = _section(rules.generate(project, "member", "reviewer", "x"))
    assert reviewer == f"{HEADING}\n\n{_items('reviewer')}\n"


def test_every_item_switched_off_and_nothing_added_leaves_no_section() -> None:
    every = [key for key, roles, _ in CONTRACT_ITEMS if "tester" in roles]
    project = _project(settings={"role_rules": {"tester": {"builtin_off": every}}})
    assert HEADING not in rules.generate(project, "member", "tester", "x")
    assert HEADING in rules.generate(project, "member", "coder", "x")


def test_an_item_the_hub_adds_later_is_on_where_every_earlier_one_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§6.9: a later item reads as on in every project, also one that switched every earlier
    item off; there is no switch that covers items yet to come."""
    every = [key for key, roles, _ in CONTRACT_ITEMS if "coder" in roles]
    project = _project(settings={"role_rules": {"coder": {"builtin_off": every}}})
    monkeypatch.setattr(
        rules, "BUILTIN_ITEMS", {**rules.BUILTIN_ITEMS, "later": (("coder",), "a later item")}
    )
    assert _section(rules.generate(project, "member", "coder", "x")) == (
        f"{HEADING}\n\n- In every change, make sure: a later item\n\n"
    )


def test_a_coder_checklist_follows_the_items() -> None:
    project = _project(settings={"role_rules": {"coder": {"checklist": ["no new dependency"]}}})
    assert _section(rules.generate(project, "member", "coder", "x")) == (
        f"{HEADING}\n\n{_items('coder')}- In every change, make sure: no new dependency\n\n"
    )


@pytest.mark.parametrize(
    ("role", "reads_as"),
    [("blue-team", "coder"), ("purple-team", "reviewer"), ("red-team", "tester")],
)
def test_a_security_team_reads_the_lines_of_the_role_it_counts_as(role: str, reads_as: str) -> None:
    project = _project()
    assert _section(rules.generate(project, "member", role, "x")) == _section(
        rules.generate(project, "member", reads_as, "x")
    )


def test_a_project_role_reads_the_lines_of_its_base() -> None:
    roles = [{"name": "legal", "base": "purple-team", "guide": None, "guide_by": None}]
    project = _project(roles=roles)
    assert _section(rules.generate(project, "member", "legal", "x")) == _section(
        rules.generate(project, "member", "reviewer", "x")
    )


@pytest.mark.parametrize("role", ["manager", "writer", "ops", "designer", "proxy", "unknown"])
def test_a_role_that_is_none_of_the_three_gets_no_lines(role: str) -> None:
    assert HEADING not in rules.generate(_project(), "member", role, "x")


def test_the_lines_say_what_the_contract_says() -> None:
    for kept in (
        "a subagent with a fresh context, one subagent per card",
        "the subagent never does",
        "the diff or the cites",
        "`Ran`",
        "what it learned",
        "check that report before you send anything from it",
    ):
        assert kept in rules.SUBAGENT
    assert "never in your own" in rules.SUBAGENT_REVIEW
    assert rules.CHECKLIST == OPENING


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def _events(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(select(t.event).where(t.event.c.kind == kind).order_by(t.event.c.seq))
        )


def _version(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(t.project.c.rules_version)).scalar_one())


def test_set_read_and_served_to_the_role(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    reviewer = flow.agent(make_client, owner, role="reviewer")
    coder = flow.agent(make_client, owner, role="coder")
    assert "role_rules" not in owner.get(BASE).json()["settings"]
    assert _items("coder") in coder.get(f"{BASE}/rules").text  # on without role_rules
    assert _items("coder") in coder.resume().json()["rules"]["markdown"]
    before = _version(migrated)
    response = owner.patch(BASE, {"settings": {"role_rules": SET}})
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["role_rules"] == SET
    assert coder.get(BASE).json()["settings"]["role_rules"] == SET
    assert _version(migrated) == before + 1
    [updated] = [
        e
        for e in _events(migrated, "project_updated")
        if "settings.role_rules" in e.payload["fields"]
    ]
    assert updated.payload == {
        "fields": {
            "settings.role_rules": {
                "coder": {"subagent_per_card": True},
                "reviewer": {"subagent_per_card": True, "checklist": True},
                "tester": {"checklist": True},
            }
        }
    }
    assert _events(migrated, "rules_changed")[-1].payload == {
        "version": before + 1,
        "reason": "settings.role_rules",
    }
    text = reviewer.get(f"{BASE}/rules").text
    assert rules.SUBAGENT_REVIEW in text
    assert "- In every review, check: a test fails without it" in text
    assert reviewer.resume().json()["rules"]["markdown"].count(HEADING) == 1
    coder_text = coder.get(f"{BASE}/rules").text
    assert rules.SUBAGENT in coder_text and rules.SUBAGENT_REVIEW not in coder_text


def test_the_same_value_again_changes_nothing_and_null_removes(
    owner: flow.Human, migrated: Engine
) -> None:
    owner.patch(BASE, {"settings": {"role_rules": SET}})
    before = _version(migrated)
    count = len(_events(migrated, "project_updated"))
    assert owner.patch(BASE, {"settings": {"role_rules": SET}}).status_code == 200
    assert owner.patch(BASE, {"settings": {"language": "de"}}).status_code == 200
    assert _version(migrated) == before
    assert len(_events(migrated, "project_updated")) == count + 1  # the language alone
    removed = owner.patch(BASE, {"settings": {"role_rules": None}})
    assert "role_rules" not in removed.json()["settings"]
    assert _events(migrated, "project_updated")[-1].payload == {
        "fields": {"settings.role_rules": None}
    }
    assert _version(migrated) == before + 1


def test_a_value_without_effect_is_kept_but_moves_no_rules_version(
    owner: flow.Human, migrated: Engine
) -> None:
    """`false` and `[]` read like an absent key, every built-in item on and nothing added:
    stored as given (the hub never filters silently), announced as a settings change, but the
    rules text is the same, so `rules_version` stays (c47w at #1279: {} → false → [] went
    1 → 4)."""
    before = _version(migrated)
    count = len(_events(migrated, "rules_changed"))
    announced = len(_events(migrated, "project_updated"))
    values: tuple[dict[str, Any] | None, ...] = (
        {"coder": {"subagent_per_card": False}},
        {"coder": {"subagent_per_card": False}, "reviewer": {"checklist": []}},
        {"reviewer": {}},
        None,
    )
    for value in values:
        answer = owner.patch(BASE, {"settings": {"role_rules": value}})
        assert answer.status_code == 200, answer.text
        assert answer.json()["settings"].get("role_rules") == value
    assert _version(migrated) == before
    assert len(_events(migrated, "rules_changed")) == count
    updated = _events(migrated, "project_updated")[announced:]
    assert [u.payload["fields"] for u in updated] == [
        {"settings.role_rules": {"coder": {"subagent_per_card": False}}},
        {
            "settings.role_rules": {
                "coder": {"subagent_per_card": False},
                "reviewer": {"checklist": True},
            }
        },
        {"settings.role_rules": {"reviewer": {}}},
        {"settings.role_rules": None},
    ]
    assert owner.patch(BASE, {"settings": {"role_rules": SET}}).status_code == 200
    assert _version(migrated) == before + 1  # a value with effect still moves it


def test_switching_items_off_and_on_again_bumps_and_is_announced_as_stored(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """§6.1: `builtin_off` is named in `project_updated` as stored; switching an item off
    changes the role's lines and bumps once with the reason `settings.role_rules`, and emptying
    the list brings the items back, which is a change as well."""
    coder = flow.agent(make_client, owner, role="coder")
    before = _version(migrated)
    value = {"coder": {"builtin_off": ["decision_context", "no_duplication"]}}
    response = owner.patch(BASE, {"settings": {"role_rules": value}})
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["role_rules"] == value
    assert _version(migrated) == before + 1
    assert _events(migrated, "project_updated")[-1].payload == {
        "fields": {"settings.role_rules": value}
    }
    assert _events(migrated, "rules_changed")[-1].payload == {
        "version": before + 1,
        "reason": "settings.role_rules",
    }
    text = coder.get(f"{BASE}/rules").text
    assert _items("coder", ("decision_context", "no_duplication")) in text
    assert "no logic is duplicated" not in text
    emptied: dict[str, Any] = {"coder": {"builtin_off": []}}
    assert owner.patch(BASE, {"settings": {"role_rules": emptied}}).status_code == 200
    assert _version(migrated) == before + 2
    assert _items("coder") in coder.get(f"{BASE}/rules").text


def test_a_builtin_off_that_reads_the_same_moves_no_rules_version(
    owner: flow.Human, migrated: Engine
) -> None:
    """§6.1: the hub compares each role's lines as they read before and after the PATCH, so a
    list in another order, beside values without effect, changes no line and bumps nothing;
    it is still stored and announced."""
    first = {"coder": {"builtin_off": ["card_scope", "bounded_load"]}}
    assert owner.patch(BASE, {"settings": {"role_rules": first}}).status_code == 200
    before = _version(migrated)
    count = len(_events(migrated, "rules_changed"))
    announced = len(_events(migrated, "project_updated"))
    reordered = {
        "coder": {"builtin_off": ["bounded_load", "card_scope"], "subagent_per_card": False},
        "tester": {"builtin_off": []},
    }
    response = owner.patch(BASE, {"settings": {"role_rules": reordered}})
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["role_rules"] == reordered
    assert _version(migrated) == before
    assert len(_events(migrated, "rules_changed")) == count
    assert len(_events(migrated, "project_updated")) == announced + 1


def test_one_patch_with_other_rules_inputs_bumps_once_with_its_own_reason(
    owner: flow.Human, migrated: Engine
) -> None:
    before = _version(migrated)
    count = len(_events(migrated, "rules_changed"))
    body = {"settings": {"role_rules": SET}, "rules_markdown": "new", "reason": "tighter reviews"}
    assert owner.patch(BASE, body).status_code == 200
    assert _version(migrated) == before + 1
    changed = _events(migrated, "rules_changed")
    assert len(changed) == count + 1
    assert changed[-1].payload == {"version": before + 1, "reason": "tighter reviews"}


def test_a_value_without_effect_does_not_name_the_bump_another_input_made(
    owner: flow.Human, migrated: Engine
) -> None:
    """The reason `settings.role_rules` is for a PATCH whose role rules changed the rules;
    one whose role rules added nothing leaves the bump to the input that made it (e5kk at
    #1486)."""
    before = _version(migrated)
    body = {"settings": {"role_rules": {"coder": {"subagent_per_card": False}}}}
    assert owner.patch(BASE, {**body, "rules_markdown": "new"}).status_code == 200
    assert _version(migrated) == before + 1
    assert _events(migrated, "rules_changed")[-1].payload == {"version": before + 1}


@pytest.mark.parametrize(
    ("body", "marks"),
    [
        ({"settings": {"role_rules": SET}, "state": "review"}, ["state_changed"]),
        (
            {"settings": {"role_rules": SET}, "policy": {"done_authority": "tester"}},
            ["policy_changed"],
        ),
        (
            {"state": "review", "policy": {"done_authority": "tester"}, "rules_markdown": "new"},
            ["state_changed", "policy_changed"],
        ),
    ],
)
def test_a_patch_with_its_own_rules_event_still_bumps_once(
    owner: flow.Human, migrated: Engine, body: dict[str, Any], marks: list[str]
) -> None:
    """A state_changed or policy_changed marks the PATCH's one new version; the rules inputs
    beside it write no rules_changed of their own (§6.1)."""
    before = _version(migrated)
    count = len(_events(migrated, "rules_changed"))
    response = owner.patch(BASE, {**body, "reason": "both"})
    assert response.status_code == 200, response.text
    assert _version(migrated) == before + 1
    assert len(_events(migrated, "rules_changed")) == count
    for kind in marks:
        assert _events(migrated, kind)[-1].payload["rules_version"] == before + 1
    with migrated.connect() as conn:
        marker = conn.execute(select(t.project.c.rules_changed_seq)).scalar_one()
    assert marker == _events(migrated, marks[-1])[-1].seq


def test_items_are_stored_trimmed_up_to_the_limits(owner: flow.Human) -> None:
    longest = "x" * 300
    items = [f"  {longest}  ", *(f"item {n}" for n in range(29))]
    response = owner.patch(BASE, {"settings": {"role_rules": {"tester": {"checklist": items}}}})
    assert response.status_code == 200, response.text
    stored = response.json()["settings"]["role_rules"]["tester"]["checklist"]
    assert stored[0] == longest and len(stored) == 30


@pytest.mark.parametrize("blank", ["\u3164", "\u2800", "\u115f\u1160", "\u034f"])
def test_only_the_plain_text_set_is_checked_so_a_blank_looking_item_is_stored(
    owner: flow.Human, blank: str
) -> None:
    """§6.1, §1.7.1: the plain-text rule's categories are refused; a character outside them
    that shows nothing counts as text, as the contract says, so the item is stored, not
    `empty_item`."""
    response = owner.patch(BASE, {"settings": {"role_rules": {"tester": {"checklist": [blank]}}}})
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["role_rules"]["tester"]["checklist"] == [blank]


@pytest.mark.parametrize(
    "item", ["café, naïve, Ærø", "emoji 🙂 and 🚀", "日本語", "a – b — c", "love ❤️ it"]
)
def test_an_item_of_letters_accents_and_emoji_is_stored(owner: flow.Human, item: str) -> None:
    """§1.7.1: letters of every script, accents and emoji are plain text; U+FE0F is a
    combining mark (Mn), outside the set, so it passes in a checklist item (§6.1)."""
    response = owner.patch(BASE, {"settings": {"role_rules": {"tester": {"checklist": [item]}}}})
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["role_rules"]["tester"]["checklist"] == [item]


@pytest.mark.parametrize(
    ("escaped", "category"),
    [(b"\\ud800", "Cs"), (b"\\udfff", "Cs"), (b"\\ue000", "Co"), (b"\\u0378", "Cn")],
)
def test_an_item_with_a_character_the_plain_text_rule_refuses_is_multiline(
    owner: flow.Human, migrated: Engine, escaped: bytes, category: str
) -> None:
    """§6.1 "each plain text on one line", §1.7.1: a lone surrogate (Cs), a private-use
    character (Co) and an unassigned code point (Cn) are refused like Cc, Cf, Zl and Zp, with
    the same reason, and never stored. Sent as the JSON escape, so a lone surrogate reaches
    the handler, which the client's own encoder would not send; the answer is a 400, not a
    500."""
    before = _version(migrated)
    body = b'{"settings": {"role_rules": {"tester": {"checklist": ["ok", "a%sb"]}}}}' % escaped
    response = owner.raw("PATCH", BASE, body)
    assert response.status_code == 400, (category, response.text)
    assert response.headers["Maity-Error"] == "invalid"
    fields = response.json()["error"]["details"]["fields"]
    assert fields == {"settings.role_rules.tester.checklist": "multiline"}
    assert "role_rules" not in owner.get(BASE).json()["settings"]
    assert _version(migrated) == before


@pytest.mark.parametrize(
    ("role", "rules_in", "field", "error"),
    [
        ("designer", {"subagent_per_card": True}, "", "unknown_role"),
        ("purple-team", {}, "", "unknown_role"),
        ("coder", {"builtin_off": ["made_up"]}, ".builtin_off", "unknown_item"),
        ("tester", {"builtin_off": ["no_duplication"]}, ".builtin_off", "unknown_item"),
        ("coder", {"builtin_off": ["Card_Scope"]}, ".builtin_off", "unknown_item"),
        ("coder", {"builtin_off": [" card_scope"]}, ".builtin_off", "unknown_item"),
        ("coder", {"builtin_off": ["card_scope", "card_scope"]}, ".builtin_off", "duplicate"),
        ("coder", {"builtin_off": ["x", "x"]}, ".builtin_off", "unknown_item"),
        ("coder", {"builtin_off": "card_scope"}, ".builtin_off", "list_type"),
        ("tester", {"checklist": ["x", "   "]}, ".checklist", "empty_item"),
        ("tester", {"checklist": ["a\nb"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["a\tb"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["a\u2028b"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["a\u202eb"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["a\u200bb"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["a\u2066b"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["\ufeffab"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["a\u061cb"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["a\u180eb"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["a\u00adb"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["a\u2029b"]}, ".checklist", "multiline"),
        ("tester", {"checklist": ["\U0001f469\u200d\U0001f4bb"]}, ".checklist", "multiline"),
        ("reviewer", {"checklist": ["x" * 301]}, ".checklist", "too_long"),
        ("reviewer", {"checklist": ["x"] * 31}, ".checklist", "too_many"),
        ("coder", {"tone": "kind"}, ".tone", "extra_forbidden"),
    ],
)
def test_the_hub_refuses_what_it_would_otherwise_drop(
    owner: flow.Human, migrated: Engine, role: str, rules_in: Any, field: str, error: str
) -> None:
    before = _version(migrated)
    response = owner.patch(BASE, {"settings": {"role_rules": {role: rules_in}}})
    assert response.headers["Maity-Error"] == "invalid"
    fields = response.json()["error"]["details"]["fields"]
    assert fields == {f"settings.role_rules.{role}{field}": error}
    assert "role_rules" not in owner.get(BASE).json()["settings"]
    assert _version(migrated) == before


def test_a_coder_checklist_is_stored_and_served(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    """§6.1: `checklist` is allowed for `coder` too; its items follow the built-in items."""
    coder = flow.agent(make_client, owner, role="coder")
    value = {"coder": {"checklist": ["  no new dependency  "]}}
    response = owner.patch(BASE, {"settings": {"role_rules": value}})
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["role_rules"] == {
        "coder": {"checklist": ["no new dependency"]}
    }
    text = coder.get(f"{BASE}/rules").text
    assert f"{_items('coder')}- In every change, make sure: no new dependency\n" in text


@pytest.mark.parametrize(
    "given",
    [{"role_rules": SET}, {"role_rules": None}, {"role_rules": {"coder": {"builtin_off": []}}},
     {"role_rules": {"reviewer": {"builtin_off": ["card_scope"]}}}],
)  # fmt: skip
def test_an_agent_never_writes_the_rules_it_works_under(
    owner: flow.Human, make_client: ClientFactory, given: dict[str, Any]
) -> None:
    admin = flow.agent(make_client, owner, role="admin")
    for body in ({"settings": given}, {"settings": {**given, "onboarding": None}}):
        response = admin.patch(BASE, body)
        assert response.headers["Maity-Error"] == "forbidden", response.text
        assert response.json()["error"]["details"] == {"reason": "humans_only"}
    assert "role_rules" not in owner.get(BASE).json()["settings"]


def test_a_member_human_may_not_write_them_either(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    """`role_rules` is `project:admin`'s (§6.28): a human with trust `member` is refused too."""
    member = flow.human(make_client, migrated, "member")
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    factory.membership(migrated, project_id, "member", human_id=member.id)
    for value in (SET, {"coder": {"builtin_off": ["card_scope"]}}):
        response = member.patch(BASE, {"settings": {"role_rules": value}})
        assert response.status_code == 403, response.text
        assert response.json()["error"]["details"]["scope"] == "project:admin"
    assert "role_rules" not in owner.get(BASE).json()["settings"]
