"""docs/api.md §16.9: a person's public page, and `public_profile` and `public_bio` of
`PATCH /me`."""

from __future__ import annotations

import html
import unicodedata
from typing import Any

import pytest
from sqlalchemy import Engine, select, update

from maity_hub import clock, moderation, public_pages, public_people
from maity_hub import tables as t
from maity_hub.plain_text import NOT_PLAIN, plain, plain_name
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_account_deletion import admin_first, ask_deletion, person, press, token_of
from tests.test_moderation import resolve
from tests.test_public_pages import only_the_frames_script
from tests.test_reports import report  # noqa: F401  (the fixture)
from tests.test_reports import team as team
from tests.test_two_factor import Clock
from tests.test_two_factor import moment as moment  # noqa: F401  (the clock fixture)


def pages(make_client: ClientFactory) -> ClientFactory:
    """A client factory for a hub that serves pages."""
    return lambda **kw: make_client(public_pages=True, **kw)


def visitor(make_client: ClientFactory) -> Any:
    return make_client(public_pages=True)


def shown(client: Any, handle: str = "maintainer") -> str | None:
    """The page's text, or None when the address is the app shell."""
    got = client.get(f"/{handle}")
    assert got.status_code == 200
    return None if "<title>dashboard</title>" in got.text else str(got.text)


def test_a_new_profile_is_public_and_has_its_page(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(pages(make_client), migrated)
    own = who.get("/me").json()["member"]
    assert (own["public_profile"], own["public_bio"]) == (True, None)
    text = shown(visitor(make_client))
    assert text is not None and 'name="robots"' not in text


def test_a_profile_turned_off_keeps_handle_and_name_out_of_search(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(pages(make_client), migrated)
    anyone = visitor(make_client)
    set_ = who.patch("/me", {"public_profile": True, "public_bio": "I build agents."})
    assert set_.status_code == 200, set_.text
    assert set_.json()["member"]["public_profile"] is True
    assert who.get("/me").json()["member"]["public_bio"] == "I build agents."
    text = shown(anyone)
    assert text is not None
    assert "<h1>" in text and "I build agents." in text and "maintainer" in text
    assert '<link rel="canonical" href="https://hub.example/maintainer">' in text
    assert "<title>" in text and only_the_frames_script(text)
    assert "<loc>https://hub.example/maintainer</loc>" in anyone.get("/sitemap.xml").text
    # off: in the same call the page keeps handle and name only, and leaves search
    assert who.patch("/me", {"public_profile": False}).status_code == 200
    off = shown(anyone)
    assert off is not None and "maintainer" in off and "I build agents." not in off
    assert '<meta name="robots" content="noindex">' in off
    assert anyone.get("/maintainer").headers["x-robots-tag"] == "noindex"
    assert anyone.get("/maintainer?as=public").headers["x-robots-tag"] == "noindex"
    assert "<loc>https://hub.example/maintainer</loc>" not in anyone.get("/sitemap.xml").text
    data = anyone.get("/api/v1/public/pages/maintainer").json()["data"]
    assert data["bio"] is None and data["projects"] == [] and "website" not in data
    # and a stored bio stays the person's own
    assert who.get("/me").json()["member"]["public_bio"] == "I build agents."


def test_editing_the_bio_renders_the_page_again(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(pages(make_client), migrated)
    anyone = visitor(make_client)
    who.patch("/me", {"public_profile": True, "public_bio": "first words"})
    first = anyone.get("/maintainer")
    who.patch("/me", {"public_bio": "second <b>words</b>"})
    second = anyone.get("/maintainer")
    assert "first words" not in second.text
    assert "second &lt;b&gt;words&lt;/b&gt;" in second.text  # text, never markup
    assert second.headers["etag"] != first.headers["etag"]
    who.patch("/me", {"public_bio": None})  # cleared
    assert "second" not in anyone.get("/maintainer").text
    assert who.get("/me").json()["member"]["public_bio"] is None


@pytest.mark.parametrize(
    ("bio", "problem"),
    [
        ("a" * 281, "too_long"),
        ("line\nbreak", "control_character"),
        ("tab\there", "control_character"),
        ("nul\x00", "control_character"),
        ("flip ‮ this", "control_character"),
        ("isolate ⁦ this", "control_character"),
        ("carriage\rreturn", "control_character"),
        ("unit\x1fseparator", "control_character"),
        # a refused character is named before the length
        ("\x00" + "a" * 281, "control_character"),
        (chr(0x202E) + "a" * 281, "control_character"),
    ],
)
def test_a_bio_the_contract_refuses_is_invalid(
    make_client: ClientFactory, migrated: Engine, bio: str, problem: str
) -> None:
    who = flow.human(make_client, migrated)
    refused = who.patch("/me", {"public_bio": bio})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"public_bio": problem}
    assert who.get("/me").json()["member"]["public_bio"] is None


def test_a_bio_of_280_characters_and_an_empty_text(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(make_client, migrated)
    assert who.patch("/me", {"public_bio": "ä" * 280}).status_code == 200
    assert who.patch("/me", {"public_bio": ""}).json()["member"]["public_bio"] is None


def test_a_bio_counts_code_points_not_utf16_units(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """A character outside the BMP is one of the 280, as the demo API counts it too."""
    who = flow.human(make_client, migrated)
    emoji = chr(0x1F600)
    taken = who.patch("/me", {"public_bio": emoji * 280})
    assert taken.status_code == 200, taken.text
    assert taken.json()["member"]["public_bio"] == emoji * 280
    refused = who.patch("/me", {"public_bio": emoji * 281})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"public_bio": "too_long"}


# --- what a bio holds under the plain-text rule (tsk-meba3dzxhg3z) ----------------------------

# The nine bidirectional overrides and isolates, refused before the bio took the plain-text
# rule and refused under it (§16.9).
BIO_BIDI = [chr(code) for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A))]


def _text(*parts: str | int) -> str:
    """A text of ASCII parts and code points, so no character a reader cannot see stands in
    the source."""
    return "".join(part if isinstance(part, str) else chr(part) for part in parts)


# Text a bio keeps today and keeps under the plain-text rule, with a name's emoji exception or
# without it.
BIO_KEPT = {
    "scripts": _text("Zo", 0xEB, " ", 0x540D, 0x524D, " ", 0x0645, 0x0631, 0x062D, 0x0628),
    "emoji": _text("builds ", 0x1F916, " agents"),
    "vs16": _text(0x2764, 0xFE0F, " open source"),
    "keycap": _text("team 1", 0xFE0F, 0x20E3),
    "flag": _text("from ", 0x1F1E6, 0x1F1F9),
    "untrimmed": "  spaces around  ",
    "markup": 'a <b>bold</b> & "quoted" text',
}

# Accepted before the plain-text rule; refused as `control_character` under it, as under a
# name's rule with its emoji exception. One row per kind.
BIO_FLIPS = {
    "DEL": _text("a", 0x7F, "b"),
    "C1": _text("a", 0x85, "b"),
    "ZWSP": _text("a", 0x200B, "b"),
    "ZWNJ": _text("a", 0x200C, "b"),
    "ZWJ": _text("a", 0x200D, "b"),  # between letters: refused by the name rule too
    "LRM": _text("a", 0x200E, "b"),
    "RLM": _text("a", 0x200F, "b"),
    "ALM": _text("a", 0x061C, "b"),
    "soft-hyphen": _text("a", 0x00AD, "b"),
    "BOM": _text(0xFEFF, "ab"),
    "tag": _text("a", 0xE0041, "b"),
    "Zl": _text("a", 0x2028, "b"),
    "Zp": _text("a", 0x2029, "b"),
    "private-use": _text("a", 0xE000, "b"),
    "unassigned": _text("a", 0x0378, "b"),
}

# An emoji ZWJ sequence (D2): accepted before the plain-text rule; refused under `plain`, which
# the bio takes (the owner's option A), though `plain_name` would keep it.
BIO_FLIPS_EMOJI_ZWJ = {
    "family": _text(0x1F468, 0x200D, 0x1F469, 0x200D, 0x1F467),
    "technologist": _text(0x1F469, 0x200D, 0x1F4BB),
}

# A bio with nothing to read (D2): accepted today; kept under `plain`, refused under
# `plain_name` (its blank rule).
BIO_BLANK = {
    "spaces": "   ",
    "no-break-spaces": _text(0xA0, 0xA0),
    "hangul-filler": _text(0x3164),
}


def _shown_back(who: Any, anyone: Any, bio: str) -> None:
    """The stored bio as each reader gets it: `GET /me`, `GET /people/{handle}`, the public
    page's data and HTML (escaped, nothing else changed) and the export."""
    from tests.test_export import export

    assert who.get("/me").json()["member"]["public_bio"] == bio
    assert who.get("/people/maintainer").json()["public_bio"] == bio
    data = anyone.get("/api/v1/public/pages/maintainer").json()["data"]
    assert data["bio"] == bio
    text = shown(anyone)
    assert text is not None and f'<p class="sub bio">{html.escape(bio)}</p>' in text
    assert export(who).json()["account"]["public_bio"] == bio


def _accepted(make_client: ClientFactory, migrated: Engine, bio: str) -> None:
    who = flow.human(pages(make_client), migrated)
    set_ = who.patch("/me", {"public_profile": True, "public_bio": bio})
    assert set_.status_code == 200, set_.text
    assert set_.json()["member"]["public_bio"] == bio  # never trimmed
    _shown_back(who, visitor(make_client), bio)


def _refused(make_client: ClientFactory, migrated: Engine, bio: str) -> None:
    who = flow.human(pages(make_client), migrated)
    refused = who.patch("/me", {"public_profile": True, "public_bio": bio})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"public_bio": "control_character"}
    assert who.get("/me").json()["member"]["public_bio"] is None


@pytest.mark.parametrize("bad", BIO_BIDI, ids=[f"U+{ord(c):04X}" for c in BIO_BIDI])
def test_a_bio_refuses_each_bidi_override_and_isolate(
    make_client: ClientFactory, migrated: Engine, bad: str
) -> None:
    who = flow.human(make_client, migrated)
    refused = who.patch("/me", {"public_bio": f"a{bad}b"})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"public_bio": "control_character"}
    assert who.get("/me").json()["member"]["public_bio"] is None


@pytest.mark.parametrize("bio", list(BIO_KEPT.values()), ids=list(BIO_KEPT))
def test_a_bio_is_stored_and_shown_back_as_written(
    make_client: ClientFactory, migrated: Engine, bio: str
) -> None:
    _accepted(make_client, migrated, bio)


@pytest.mark.parametrize("bio", list(BIO_FLIPS.values()), ids=list(BIO_FLIPS))
def test_a_bio_refuses_what_the_plain_text_rule_refuses(
    make_client: ClientFactory, migrated: Engine, bio: str
) -> None:
    assert not plain(bio) and not plain_name(bio)
    _refused(make_client, migrated, bio)


@pytest.mark.parametrize("bio", list(BIO_FLIPS_EMOJI_ZWJ.values()), ids=list(BIO_FLIPS_EMOJI_ZWJ))
def test_a_bio_refuses_an_emoji_zwj_sequence(
    make_client: ClientFactory, migrated: Engine, bio: str
) -> None:
    assert not plain(bio) and plain_name(bio)
    _refused(make_client, migrated, bio)


@pytest.mark.parametrize("bio", list(BIO_BLANK.values()), ids=list(BIO_BLANK))
def test_a_bio_takes_one_with_nothing_to_read(
    make_client: ClientFactory, migrated: Engine, bio: str
) -> None:
    assert plain(bio) and not plain_name(bio)
    _accepted(make_client, migrated, bio)


def test_bio_problem_refuses_every_character_of_the_plain_text_set() -> None:
    """Every character of the plain-text set, by category as `test_plain_text` finds them, so
    no Unicode version's count is written here; a lone surrogate (Cs) among them."""
    every = [chr(c) for c in range(0x110000) if unicodedata.category(chr(c)) in NOT_PLAIN]
    assert len(every) > 2000
    for ch in every:
        assert public_people.bio_problem(f"a{ch}b") == "control_character", hex(ord(ch))
    assert public_people.bio_problem("a\ud800b") == "control_character"
    assert public_people.bio_problem("\udfff") == "control_character"


def test_a_stored_bio_the_plain_text_rule_refuses_is_shown_and_kept_on_another_edit(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(pages(make_client), migrated)
    anyone = visitor(make_client)
    assert who.patch("/me", {"public_profile": True}).status_code == 200
    stored = _text("a", 0x200D, "b", 0x2028, "c", 0xE000)
    with migrated.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == who.id).values(public_bio=stored))
    # Another field of the page renders it again with the stored bio, unchecked.
    edited = who.patch("/me", {"public_stats": True})
    assert edited.status_code == 200, edited.text
    assert edited.json()["member"]["public_bio"] == stored
    assert who.patch("/me", {"interface_language": "de"}).status_code == 200
    _shown_back(who, anyone, stored)


def test_a_stored_bio_the_plain_text_rule_refuses_is_refused_when_sent_again(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """An edit that sends such a stored bio back unchanged (the account form) is refused, and
    the stored bio stays as it is: accepted with the rule (changelog)."""
    who = flow.human(pages(make_client), migrated)
    assert who.patch("/me", {"public_profile": True}).status_code == 200
    stored = _text("a", 0x200D, "b")
    with migrated.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == who.id).values(public_bio=stored))
    refused = who.patch("/me", {"public_stats": True, "public_bio": stored})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"]["fields"] == {"public_bio": "control_character"}
    assert who.get("/me").json()["member"]["public_bio"] == stored


def test_a_patch_that_changes_nothing_is_refused_and_a_null_switch_too(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(make_client, migrated)
    assert who.patch("/me", {}).status_code == 400
    assert who.patch("/me", {"public_profile": None}).status_code == 400
    assert who.patch("/me", {"public_presence": None}).status_code == 400
    assert who.patch("/me", {"public_stats": None}).status_code == 400
    assert who.patch("/me", {"public_stats": "yes"}).status_code == 400


def test_an_agent_sets_neither_field(make_client: ClientFactory, migrated: Engine) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    bot = flow.agent(make_client, owner, role="admin")
    for body in (
        {"public_profile": True},
        {"public_presence": False},
        {"public_stats": True},
        {"public_bio": "hello"},
    ):
        refused = bot.patch("/me", body)
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["details"]["reason"] == "humans_only"


def test_a_suspended_person_has_no_page_and_gets_it_back_when_the_suspension_is_lifted(
    make_client: ClientFactory, migrated: Engine, settings: Any
) -> None:
    from dataclasses import replace

    who = flow.human(pages(make_client), migrated)
    anyone = visitor(make_client)
    who.patch("/me", {"public_profile": True, "public_bio": "here"})
    assert shown(anyone) is not None
    with migrated.begin() as conn:
        conn.execute(update(t.human).values(suspended_at=clock.now(), suspended_report="x"))
        public_pages.configure(replace(settings, public_pages=True))
        public_pages.touch(conn, "person", who.id)
    assert shown(anyone) is None
    with migrated.begin() as conn:
        assert moderation.unsuspend(conn, who.id) is True
    assert shown(anyone) is not None


def test_a_deleted_person_has_no_page(
    make_client: ClientFactory, migrated: Engine, moment: Clock
) -> None:
    admin_first(migrated, moment)
    pat = person(pages(make_client), migrated, moment)
    anyone = visitor(make_client)
    switched = pat.patch(
        "/me",
        {
            "public_profile": True,
            "public_bio": "hello",
            "public_stats": True,
            "public_agents": "all",
        },
    )
    assert switched.status_code == 200
    assert shown(anyone, "pat") is not None
    assert ask_deletion(pat).status_code == 202
    assert press(pat, token_of(migrated)).status_code == 200
    assert shown(anyone, "pat") is None
    with migrated.connect() as conn:
        stored = select(t.public_page).where(t.public_page.c.path.like("/pat%"))
        assert conn.execute(stored).all() == []
        row = conn.execute(select(t.human).where(t.human.c.id == pat.id)).one()
        # the text and the switches of the numbers and the agents go with the person
        assert (row.public_profile, row.public_bio, row.public_stats) == (False, None, False)
        assert row.public_agents == "public_projects"
        assert pat.id not in public_people.targets(conn)


def test_a_person_waiting_for_approval_has_no_page(
    make_client: ClientFactory, migrated: Engine, settings: Any
) -> None:
    from dataclasses import replace

    who = flow.human(pages(make_client), migrated)
    anyone = visitor(make_client)
    who.patch("/me", {"public_profile": True})
    with migrated.begin() as conn:
        conn.execute(update(t.human).values(account_status="pending"))
        public_pages.configure(replace(settings, public_pages=True))
        public_pages.touch(conn, "person", who.id)
    assert shown(anyone) is None


def test_the_sitemap_lists_the_page_and_the_instance_switch_hides_it(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(pages(make_client), migrated)
    who.patch("/me", {"public_profile": True})
    listed = visitor(make_client).get("/sitemap.xml")
    assert "<loc>https://hub.example/maintainer</loc>" in listed.text
    # a hub without the switch serves nothing, whatever the person chose
    assert "dashboard" in make_client().get("/maintainer").text


def test_every_active_account_is_a_target_whatever_it_chose(migrated: Engine) -> None:
    alice = factory.human(migrated, "alice")
    bob = factory.human(migrated, "bob")
    gone = factory.human(migrated, "gone")
    with migrated.begin() as conn:
        conn.execute(update(t.human).where(t.human.c.id == bob).values(public_profile=False))
        conn.execute(update(t.human).where(t.human.c.id == gone).values(deleted_at=clock.now()))
    with migrated.connect() as conn:
        assert public_people.targets(conn) == sorted([alice, bob])


def test_a_hidden_profile_cannot_be_made_public_again_until_the_hold_is_lifted(
    team: dict[str, Any], migrated: Engine
) -> None:
    pat = team["pat"]
    assert pat.patch("/me", {"public_profile": True}).status_code == 200
    made = report(team["owner"], {"type": "profile", "id": pat.id}, "impersonation").json()
    assert resolve(team, made["id"], "hide").status_code == 200
    assert pat.patch("/me", {"public_profile": False}).status_code == 200  # off is the person's
    refused = pat.patch("/me", {"public_profile": True})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["details"]["reason"] == "moderation_hold"
    assert (
        pat.patch("/me", {"public_bio": "still mine"}).status_code == 200
    )  # the text is not the switch
    assert resolve(team, made["id"], "dismiss").status_code == 200
    assert pat.patch("/me", {"public_profile": True}).status_code == 200


def test_a_rename_renders_the_page_again_under_the_new_handle(
    make_client: ClientFactory, migrated: Engine
) -> None:
    who = flow.human(pages(make_client), migrated)
    anyone = visitor(make_client)
    who.patch("/me", {"public_profile": True, "public_bio": "hello"})
    assert shown(anyone, "maintainer") is not None
    assert who.patch("/me", {"handle": "big-boss"}).status_code == 200
    page = shown(anyone, "big-boss")
    assert page is not None and "hello" in page and "big-boss" in page  # §6.24, §16.9
    # The old address shows no page any more: an alias is no address of its own.
    assert shown(anyone, "maintainer") is None
