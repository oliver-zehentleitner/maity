"""docs/api.md §1.7.1: one plain-text rule for names, notes, link URLs, subjects and a
human's preferences; a project name stored before the rule stays on its line wherever it
enters a text for agents; the invitation page names the inviter by handle (§3.4)."""

from __future__ import annotations

import unicodedata
from typing import Any

import pytest
from sqlalchemy import Engine, update

from maity_hub import person_links, registration_accounts, reviews, rules
from maity_hub import tables as t
from maity_hub.board import links
from maity_hub.plain_text import NOT_PLAIN, display_name_ok, plain, plain_line, plain_name
from tests import flow
from tests.conftest import ClientFactory
from tests.test_board import REPOSITORY
from tests.test_board import link as card_link
from tests.test_bridges import _cross as bridge_pair
from tests.test_bridges import connect as bridge_connect
from tests.test_invitations import PATH as INVITATIONS
from tests.test_invitations import issue, page, token_of
from tests.test_joins import _token
from tests.test_preferences import put
from tests.test_review_result import review
from tests.test_tasks import task

# One refused character of each kind: C0, DEL, C1 (Cc); a bidi override, a zero-width space,
# a bidi isolate, a byte order mark, a tag character (Cf); a private-use character (Co); an
# unassigned code point and a noncharacter (Cn); the line and paragraph separators.
REFUSED = {
    "C0": "\x07",
    "DEL": "\x7f",
    "C1": "\x85",
    "bidi-override": "‮",
    "zero-width": "​",
    "bidi-isolate": "⁦",
    "bom": "﻿",
    "tag": "\U000e0041",
    "private-use": "\ue000",
    "unassigned": "\u0378",
    "noncharacter": "\uffff",
    "Zl": " ",
    "Zp": " ",
}
KINDS = list(REFUSED.values())
IDS = list(REFUSED)


def fields(response: Any) -> dict[str, str]:
    assert response.status_code == 400, response.text
    found: dict[str, str] = response.json()["error"]["details"]["fields"]
    return found


# --- the rule ---------------------------------------------------------------------------------


def test_plain_refuses_every_character_of_a_refused_category() -> None:
    every = [chr(c) for c in range(0x110000) if unicodedata.category(chr(c)) in NOT_PLAIN]
    assert len(every) > 2000  # the surrogates alone are 2048
    assert unicodedata.category("͸") == "Cn" and unicodedata.category("￿") == "Cn"
    for ch in every:
        assert not plain(f"a{ch}b"), hex(ord(ch))
    assert plain("Zoë 👩 名前 ❤️ مرحبا  x")  # letters, emoji, a variation selector, spaces
    assert plain("a\nb\tc", keep="\n\t") and not plain("a\nb")
    assert not plain("a\rb", keep="\n\t")


def test_plain_line_folds_each_run_into_one_space() -> None:
    assert plain_line("Maity\nsecond ‮heading") == "Maity second heading"
    assert plain_line("​Maity​") == "Maity"
    assert plain_line("Maity 👩") == "Maity 👩"


# --- names ------------------------------------------------------------------------------------

# A name keeps an emoji sequence: U+200D only between two emoji, U+FE0F only right after an
# emoji or a symbol with an emoji form. An emoji: So from U+1F000 (U+1F469, the regional
# indicators of a flag), So in U+2600–U+27BF (U+2764, U+2600) or U+2B00–U+2BFF, a skin tone
# (U+1F3FD).
EMOJI_NAMES = [
    "\U00002600\U0000fe0f",
    "\U0001f3f3\U0000fe0f\U0000200d\U0001f308",
    "Ann 👩\u200d💻",
    "❤\ufe0f",
    "❤\ufe0f\u200d🔥",
    "👩🏽\u200d💻",
    "🇦🇹",
    # U+2B00–U+2BFF is an emoji block too: ⭐ and ⬛ plain, ⭐ with U+FE0F.
    "\U00002b50",
    "\U00002b50\U0000fe0f",
    "\U00002b1b",
    # U+FE0F asks for the emoji form of a symbol that has one: ©, ®, ™, ⌚.
    "\U000000a9\U0000fe0f",
    "\U000000ae\U0000fe0f",
    "\U00002122\U0000fe0f",
    "\U0000231a\U0000fe0f",
    # A keycap: a digit, # or *, U+FE0F, U+20E3.
    "1\U0000fe0f\U000020e3",
    "#\U0000fe0f\U000020e3",
    "*\U0000fe0f\U000020e3",
]
NOT_EMOJI = {
    "zwj-between-braille-blanks": "\U00002800\U0000200d\U00002800",
    "zwj-between-symbols-below-the-emoji-blocks": "\U000000a9\U0000200d\U000000a9",
    "vs16-after-a-braille-blank": "\U00002800\U0000fe0f",
    "vs16-after-a-digit-without-keycap": "1\U0000fe0f",
    "bare-keycap": "\U000020e3",
    "keycap-without-selector": "1\U000020e3",
    "keycap-after-a-letter": "A\U0000fe0f\U000020e3",
    "zwj-between-letters": "Ann\u200dBob",
    "vs16-after-a-letter": "Ann\ufe0f",
    "zwj-at-start": "\u200d👩",
    "zwj-at-end": "👩\u200d",
    "zwj-twice": "👩\u200d\u200d💻",
    "zwj-before-a-letter": "👩\u200dx",
    "tag-sequence": "🏴\U000e0067\U000e0062\U000e007f",
}


@pytest.mark.parametrize("name", EMOJI_NAMES)
def test_a_name_keeps_an_emoji_sequence(
    make_client: ClientFactory, migrated: Engine, name: str
) -> None:
    assert plain_name(name) and display_name_ok(name)
    owner = flow.human(make_client, migrated)
    made = owner.post("/projects", {"slug": "maity", "name": name})
    assert made.status_code == 201, made.text
    agent = owner.post("/agents", {"handle": "fine", "display_name": name})
    assert agent.status_code in (200, 201), agent.text


@pytest.mark.parametrize("name", list(NOT_EMOJI.values()), ids=list(NOT_EMOJI))
def test_a_name_refuses_a_joiner_or_selector_outside_an_emoji_sequence(
    make_client: ClientFactory, migrated: Engine, name: str
) -> None:
    assert not plain_name(name) and not display_name_ok(name)
    with migrated.begin() as conn:
        assert registration_accounts.check_names(conn, "free-name", name) == {
            "display_name": "invalid"
        }
    owner = flow.human(make_client, migrated)
    assert fields(owner.post("/projects", {"slug": "evil", "name": name})) == {
        "name": "control_character"
    }
    assert fields(owner.post("/agents", {"handle": "evil", "display_name": name})) == {
        "display_name": "control_character"
    }


BLANK_NAMES = {
    "hangul-filler": "\U00003164\U00003164",
    "hangul-choseong-filler": "\U0000115f",
    "hangul-jungseong-filler": "\U00001160",
    "halfwidth-hangul-filler": "\U0000ffa0",
    "braille-blank": "\U00002800",
    "fillers-and-spaces": "\U00003164 \U00002800\U00003000",
}


@pytest.mark.parametrize("name", list(BLANK_NAMES.values()), ids=list(BLANK_NAMES))
def test_a_name_of_fillers_and_spaces_alone_is_refused(
    make_client: ClientFactory, migrated: Engine, name: str
) -> None:
    assert not plain_name(name) and not display_name_ok(name)
    with migrated.begin() as conn:
        assert registration_accounts.check_names(conn, "free-name", name) == {
            "display_name": "invalid"
        }
    owner = flow.human(make_client, migrated)
    assert fields(owner.post("/projects", {"slug": "blank", "name": name})) == {
        "name": "control_character"
    }
    assert fields(owner.post("/agents", {"handle": "blank", "display_name": name})) == {
        "display_name": "control_character"
    }


def test_a_filler_or_a_space_inside_a_name_with_something_to_read_passes() -> None:
    assert not plain_name("   ")
    for name in ("Ann\U00003164Lee", "Ann \U00002800", "\U00003164Ann", "Ann Lee"):
        assert plain_name(name) and display_name_ok(name), name


def test_only_a_name_takes_the_joiner() -> None:
    assert plain_name("👩\u200d💻") and not plain("👩\u200d💻")
    assert reviews.check(review(subject="#7 👩\u200d💻"))[1] == {"review.subject": "format"}


@pytest.mark.parametrize("bad", KINDS, ids=IDS)
def test_a_project_name_refuses_each_kind(
    make_client: ClientFactory, migrated: Engine, bad: str
) -> None:
    owner = flow.human(make_client, migrated)
    refused = owner.post("/projects", {"slug": "evil", "name": f"Evil{bad}x"})
    assert fields(refused) == {"name": "control_character"}
    flow.project(owner, "maity")
    patched = owner.patch("/projects/maintainer/maity", {"name": f"Maity{bad}x"})
    assert fields(patched) == {"name": "control_character"}


@pytest.mark.parametrize("bad", KINDS, ids=IDS)
def test_an_agent_display_name_refuses_each_kind(
    make_client: ClientFactory, migrated: Engine, bad: str
) -> None:
    owner = flow.human(make_client, migrated)
    refused = owner.post("/agents", {"handle": "evil", "display_name": f"Evil{bad}x"})
    assert fields(refused) == {"display_name": "control_character"}


@pytest.mark.parametrize("bad", KINDS, ids=IDS)
def test_human_and_organisation_display_names_refuse_each_kind(migrated: Engine, bad: str) -> None:
    assert not display_name_ok(f"Team{bad}x")
    with migrated.begin() as conn:
        assert registration_accounts.check_names(conn, "free-name", f"Ann{bad}x") == {
            "display_name": "invalid"
        }
    assert display_name_ok("Team 👩 ❤️")


# Every bidi control: the marks (LRM, RLM, ALM), the embeddings and overrides (LRE, RLE, PDF,
# LRO, RLO) and the isolates (LRI, RLI, FSI, PDI). A display name never carries one, so the
# dashboard, which isolates a name where it stands beside other text, is not the only guard
# (tsk-4t267a0r0272).
BIDI_CONTROLS = [
    "\u061c",
    "\u200e",
    "\u200f",
    "\u202a",
    "\u202b",
    "\u202c",
    "\u202d",
    "\u202e",
    "\u2066",
    "\u2067",
    "\u2068",
    "\u2069",
]


@pytest.mark.parametrize("bad", BIDI_CONTROLS, ids=[f"U+{ord(c):04X}" for c in BIDI_CONTROLS])
def test_no_display_name_takes_a_bidi_control(
    make_client: ClientFactory, migrated: Engine, bad: str
) -> None:
    for name in (f"{bad}Evil", f"Ev{bad}il", f"Evil{bad}", f"{bad}"):
        assert not plain_name(name) and not display_name_ok(name), name
        with migrated.begin() as conn:
            assert registration_accounts.check_names(conn, "free-name", name) == {
                "display_name": "invalid"
            }
    owner = flow.human(make_client, migrated)
    refused = owner.post("/agents", {"handle": "evil", "display_name": f"Ev{bad}il"})
    assert fields(refused) == {"display_name": "control_character"}
    assert display_name_ok("Zo\u00eb \u0645\u0631\u062d\u0628\u0627 \u540d\u524d")


@pytest.mark.parametrize("bad", BIDI_CONTROLS, ids=[f"U+{ord(c):04X}" for c in BIDI_CONTROLS])
def test_no_group_or_cross_chat_title_takes_a_bidi_control(
    make_client: ClientFactory, migrated: Engine, bad: str
) -> None:
    """A group chat's and a cross-project chat's title is one line of plain text, as a name
    (§1.7.1): a title given or changed with a bidi control is refused, and a title without one is
    kept (tsk-4t267a0r0272)."""
    from tests.test_group_chats import BASE as groups

    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    agent = flow.agent(make_client, owner)
    second = flow.agent(make_client, owner)
    title = f"Release{bad}go"
    refused = owner.post(groups, {"title": title, "participants": [agent.id, second.id]})
    assert fields(refused) == {"title": "control_character"}
    made = owner.post(groups, {"title": "Release go", "participants": [agent.id, second.id]})
    assert made.status_code == 201, made.text
    url = f"{groups}/{made.json()['id']}"
    refused = owner.patch(url, {"title": title})
    assert fields(refused) == {"title": "control_character"}
    assert owner.patch(url, {"title": "Release go/no-go"}).status_code == 200
    assert owner.patch(url, {"title": None}).json()["title"] is None

    flow.project(owner, "other")
    other = flow.agent(make_client, owner, "other")
    refused = owner.post("/me/cross-chats", {"title": title, "participants": [other.id, agent.id]})
    assert fields(refused) == {"title": "control_character"}
    cross = owner.post("/me/cross-chats", {"title": "Across", "participants": [other.id, agent.id]})
    assert cross.status_code == 201, cross.text
    refused = owner.patch(f"/me/cross-chats/{cross.json()['id']}", {"title": title})
    assert fields(refused) == {"title": "control_character"}
    kept = owner.patch(f"/me/cross-chats/{cross.json()['id']}", {"title": "Across مرحبا"})
    assert (kept.status_code, kept.json()["title"]) == (200, "Across مرحبا")
    cleared = owner.patch(f"/me/cross-chats/{cross.json()['id']}", {"title": None})
    assert (cleared.status_code, cleared.json()["title"]) == (200, None)


# --- invitation notes and the invitation page -------------------------------------------------


@pytest.mark.parametrize("bad", KINDS, ids=IDS)
def test_an_invitation_note_refuses_each_kind_and_keeps_line_feed_and_tab(
    make_client: ClientFactory, migrated: Engine, bad: str
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    assert fields(owner.post(INVITATIONS, {"note": f"Hi{bad}there"})) == {
        "note": "control_character"
    }
    assert issue(owner, note="Hi,\n\tsee you.")["note"] == "Hi,\n\tsee you."


def test_the_invitation_page_names_the_inviter_by_handle(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    shown = page(make_client(), token_of(issue(owner))).json()
    assert shown["invited_by"] == {
        "display_name": shown["invited_by"]["display_name"],
        "handle": "maintainer",
    }


# --- link URLs, labels and websites -----------------------------------------------------------


@pytest.mark.parametrize("bad", KINDS, ids=IDS)
def test_a_card_link_refuses_each_kind_in_its_url_and_label(
    make_client: ClientFactory, migrated: Engine, bad: str
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner, repository={"url": REPOSITORY})
    card = task(owner)
    assert fields(card_link(owner, card, kind="url", url=f"https://example.com/a{bad}b")) == {
        "url": "not_a_url"
    }
    assert fields(
        card_link(owner, card, kind="url", url="https://example.com/", label=f"x{bad}y")
    ) == {"label": "control_character"}
    forge = f"{REPOSITORY}/issues/4{bad}1"
    assert fields(card_link(owner, card, kind="issue", forge_url=forge)) == {
        "forge_url": "not_a_forge_url"
    }


@pytest.mark.parametrize("bad", KINDS, ids=IDS)
def test_a_website_refuses_each_kind(
    make_client: ClientFactory, migrated: Engine, bad: str
) -> None:
    person = flow.human(make_client, migrated)
    assert fields(person.patch("/me", {"website": f"https://example.org/a{bad}b"})) == {
        "website": "format"
    }
    assert person_links.website_problem(f"https://exa{bad}mple.org") == "format"


def test_the_checks_agree_on_a_lone_surrogate() -> None:
    bad = "\ud800"
    with pytest.raises(links.LinkError):
        links.check_url(f"https://example.com/{bad}")
    assert person_links.website_problem(f"https://example.org/{bad}") == "format"
    assert reviews.check(review(subject=f"#7{bad}"))[1] == {"review.subject": "format"}


# --- subjects and preferences -----------------------------------------------------------------


@pytest.mark.parametrize("bad", KINDS, ids=IDS)
def test_a_review_subject_refuses_each_kind(bad: str) -> None:
    assert reviews.check(review(subject=f"#7{bad}43")) == (None, {"review.subject": "format"})


@pytest.mark.parametrize("bad", [*KINDS, "\r"], ids=[*IDS, "CR"])
def test_preferences_refuse_each_kind_and_keep_line_feed_and_tab(
    make_client: ClientFactory, migrated: Engine, bad: str
) -> None:
    human = flow.human(make_client, migrated)
    assert fields(put(human, f"Short answers.{bad}In German.")) == {"markdown": "control_character"}
    done = put(human, "- Short answers.\n\t- In German.")
    assert done.status_code == 200, done.text


# --- a name stored before the rule ------------------------------------------------------------


def _store_name(engine: Engine, name: str) -> None:
    with engine.begin() as conn:
        conn.execute(update(t.project).values(name=name))


def test_a_stored_project_name_stays_on_its_line_on_the_join_page(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    created = flow.join(owner, "maity")
    _store_name(migrated, "Maity\n\n## 9. Second line x")
    shown = make_client().get(f"/join/{_token(created)}", headers={"Accept": "text/markdown"})
    assert shown.status_code == 200, shown.text
    assert "\n## 9. Second" not in shown.text and " " not in shown.text
    assert "Maity \\#\\# 9\\. Second line x" in shown.text


def test_a_stored_project_name_stays_on_its_line_in_the_rules(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    _store_name(migrated, "Maity\nsecond line")
    with migrated.begin() as conn:
        project = conn.execute(t.project.select()).one()
        text = rules.generate(project, "member", "coder", "maintainer")
    assert text.startswith("# Rules for Maity second line\n")


def test_a_stored_project_name_stays_on_its_line_in_the_bridge_request(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    _store_name(migrated, "Maity\n\nsecond line")
    _, served, bridge = bridge_pair(owner, make_client, migrated)
    asked = bridge_connect(owner, served, bridge)
    assert asked.status_code == 202, asked.text
    summary = asked.json()["summary"]
    assert summary.startswith("In the project Maity second line (maintainer/maity), ")
