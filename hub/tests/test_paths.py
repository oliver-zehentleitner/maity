"""The reserved first segments and the hub's own paths against the contract (docs/api.md
§16.11): the list in the code is the list in the document."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from sqlalchemy import Engine

from maity_hub import paths

API_MD = Path(__file__).resolve().parents[2] / "docs" / "api.md"


def _section() -> str:
    text = API_MD.read_text(encoding="utf-8")
    start = text.index("### 16.11 Paths and the app shell")
    return text[start : text.index("\n## 17.", start)]


def _words(after: str, until: str) -> set[str]:
    section = _section()
    block = section[section.index(after) :]
    block = block[: block.index(until)]
    return set(re.findall(r"`([a-z][a-z-]*)`", block))


def test_the_reserved_first_segments_are_the_contracts() -> None:
    listed = _words("The list:", "`components`, `health` and `imprint` name no route")
    assert frozenset(listed) == paths.RESERVED_FIRST


def test_the_load_test_handle_pattern_is_the_contracts() -> None:
    """The sentence next to the reserved-words list is the pattern in the code."""
    section = re.sub(r"\s+", " ", _section())
    found = re.search(
        r"form `([^`]+)` followed by digits is reserved too, "
        r"for the load-test accounts \(`maity-hub loadtest seed`\)",
        section,
    )
    assert found is not None
    assert paths.LOADTEST_HANDLE.pattern == found.group(1) + "[0-9]+"


def test_the_seed_names_its_accounts_by_the_reserved_pattern() -> None:
    """`loadtest.purge` picks the seed's accounts with `paths.LOADTEST_HANDLE`, no pattern of
    its own: what the seed names an account is what the pattern reserves."""
    from maity_hub import loadtest

    assert paths.LOADTEST_HANDLE.pattern == loadtest.PREFIX + "[0-9]+"
    assert not hasattr(loadtest, "HANDLE")


def test_every_project_view_the_contract_names_is_reserved_as_a_slug() -> None:
    section = _section()
    row = next(
        line for line in section.splitlines() if line.startswith("| `/<owner>/<slug>/<view>")
    )
    views = {
        word.split("/")[0]
        for word in re.findall(r"`([a-z][a-z/-]*?)(?:<[^`]*)?`", row.split("|")[2])
        if word != "message"
    }
    assert views - {"jour-fixe"} <= paths.PROJECT_VIEWS, views - paths.PROJECT_VIEWS


def test_team_is_a_view_and_members_stays_reserved_beside_it() -> None:
    assert {"team", "members"} <= paths.PROJECT_VIEWS


def test_runners_stays_reserved_as_a_slug_but_is_no_view() -> None:
    """The project's runners are the Settings tab `settings/runners` (tsk-ert2k23kr5m4): the old
    `/<owner>/<slug>/runners` names nothing, yet no project may take the slug `runners`."""
    assert "runners" in paths.PROJECT_VIEWS
    assert paths.never_a_page("/someone/project/runners")
    assert not paths.never_a_page("/someone/project/settings/runners")


def test_the_words_that_own_the_second_segment_are_the_ones_never_a_page_reads_there() -> None:
    """`SECOND_SEGMENT_WORDS` is exactly the reserved slugs for which the shell reads
    `/<owner>/<word>…` otherwise than an ordinary project's address, so that a word given a page
    at the second segment later cannot slip past `reserved_holders` (§16.11, "When the list
    grows"). Every other reserved slug answers as a free slug does at every depth."""
    from maity_hub import namespace

    reserved = namespace.ROUTE_WORDS | paths.PROJECT_VIEWS
    tails = ["", *sorted(paths.PROJECT_VIEWS), "no-view", "why/a/b/c/d/e/f", "board/x/y/z/w"]

    def reading(slug: str) -> list[bool]:
        return [paths.never_a_page(f"/someone/{slug}/{tail}".rstrip("/")) for tail in tails]

    free = reading("widget")
    assert "widget" not in reserved
    special = {word for word in reserved if reading(word) != free}
    assert special == paths.SECOND_SEGMENT_WORDS


def test_the_hub_paths_are_the_contracts() -> None:
    section = _section()
    table = section[section.index("**Hub paths.**") : section.index("The join host is unchanged")]
    first = {
        re.match(r"/([a-z.-]+)", cell).group(1)  # type: ignore[union-attr]
        for cell in re.findall(r"\| `(/[^`|]+)`", table)
    }
    first = {segment.split(".")[0] for segment in first}
    assert {"api", "assets", "join", "r", "mail", "badge"} <= first
    assert {"api", "assets", "join", "r", "mail", "badge"} <= paths.HUB_FIRST
    assert paths.HUB_FIRST - first <= {"impressum", "privacy", "terms"}


@pytest.mark.parametrize(
    ("path", "hub"),
    [
        ("/api/v1/health", True),
        ("/assets/js/app.js", True),
        ("/join/abc", True),
        ("/r/abc", True),
        ("/mail/verify/abc", True),
        ("/badge/a/b.svg", True),
        ("/robots.txt", True),
        ("/sitemap.xml", True),
        ("/sitemap-2.xml", True),
        ("/impressum", True),
        ("/privacy/2026-01-01T00:00:00Z", True),
        ("/terms", True),
        ("/", False),
        ("/login", False),
        ("/maintainer/maity/board", False),
        ("/some-handle", False),
        ("/apiary", False),
        ("/sitemap.xml.bak", False),
    ],
)
def test_which_paths_the_hub_answers_itself(path: str, hub: bool) -> None:
    assert paths.is_hub_path(path) is hub


@pytest.mark.parametrize(
    ("raw_path", "invitation"),
    [
        ("/invite/tok", True),
        ("//invite/tok", True),  # the dashboard skips empty segments (nte-zvjjfj9g95bh)
        ("/invite//tok", True),
        ("///invite/tok/", True),
        ("/%69nvite/tok", True),  # its first segment decoded, as the dashboard decodes it
        ("/invite/%E0%A4%A", True),  # a broken escape in the token is still one
        ("/invite", False),  # the person invitations of one's projects: no token
        ("/invite/", False),
        ("/invite%2Ftok", False),  # an encoded slash stays in its segment
        ("/invites/tok", False),
        ("/someone/invite/tok", False),
    ],
)
def test_which_paths_the_dashboard_draws_as_an_invitation(raw_path: str, invitation: bool) -> None:
    assert paths.is_invitation(raw_path) is invitation


def test_a_word_that_is_reserved_and_already_held_is_named_and_stops_the_migration(
    migrated: Engine,
    database_url: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import insert, select

    from maity_hub import cli, clock, namespace
    from maity_hub import tables as t
    from tests import factory

    with migrated.connect() as conn:
        assert namespace.reserved_holders(conn) == []
    factory.human(migrated, "login")
    project_id = factory.project(migrated, "board")
    # A project alias that holds a reserved word is not named and stops nothing: it cannot be
    # renamed, and it keeps leading to its project (§16.11, "When the list grows").
    with migrated.begin() as conn:
        owner_id = conn.execute(
            select(t.project.c.owner_id).where(t.project.c.id == project_id)
        ).scalar_one()
        for word in ("outsiders", "claim-requests"):
            conn.execute(
                insert(t.project_alias).values(
                    project_id=project_id,
                    **namespace.owner_values(owner_id),
                    slug=word,
                    created_at=clock.now(),
                )
            )
    with migrated.connect() as conn:
        assert namespace.reserved_holders(conn) == ["handle 'login'", "slug 'board'"]
    monkeypatch.setenv("MAITY_DATABASE_URL", database_url)
    assert cli.main(["migrate"]) != 0
    err = capsys.readouterr().err
    assert "handle 'login', slug 'board'" in err
    assert "alias" not in err
