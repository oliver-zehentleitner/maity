"""The shapes in `maity.names` are what the hub may still hold of each kind, and each place that
checks a name takes the kind that arrives there and the whole string (tsk-78pg4qz00d6t; the
patterns moved to one module in tsk-egaycsbdwmeq)."""

from __future__ import annotations

import email.message
import re
from pathlib import Path
from typing import Any

import pytest
from maity_runner import config, supervisor, workspace

from maity import hub, names, onboarding, state
from maity import session as session_module
from maity.commands import join as join_module
from maity.runner import scratchop

REPO = Path(names.__file__).resolve().parents[3]
HUB = REPO / "hub" / "src" / "maity_hub"
# The longest handle the hub issues now (31), one more, an owner's handle of the kind the hub's
# operator command once took (40), and the longest owner, slug or token (63) and one more.
H31, H32, H40 = "a" * 31, "a" * 32, "a" * 40
S63, S64 = "a" * 63, "a" * 64

NOT_A_NAME = ["", "-a", "-ab", "A", "Ab", "a_b", "a.b", "a b", "a/b", "ab/cd", "ä", "äb", S64]


@pytest.mark.parametrize("value", ["ab", "a-", "0-9", "a-b", H31])
def test_an_agent_s_handle_is_two_to_31_characters(value: str) -> None:
    assert re.fullmatch(names.HANDLE_TEXT, value)


@pytest.mark.parametrize("value", ["a", "0", H32, H40, S63])
def test_an_agent_s_handle_of_one_character_or_more_than_31_is_none(value: str) -> None:
    assert not re.fullmatch(names.HANDLE_TEXT, value)


@pytest.mark.parametrize("value", ["ab", "a-", "0-9", H31, H32, H40, S63])
def test_an_owner_s_handle_as_read_is_two_to_63_characters(value: str) -> None:
    assert names.OWNER.fullmatch(value)


@pytest.mark.parametrize("value", ["a", "0", S64])
def test_an_owner_s_handle_of_one_character_or_more_than_63_is_none(value: str) -> None:
    assert not names.OWNER.fullmatch(value)


def test_an_owner_s_bound_is_the_one_the_hub_s_operator_command_had() -> None:
    """No file of the hub holds it any more, so it is pinned here as written: until hub commit
    cfeb2b8f (tsk-jwk25nq0e20v) `owner create` and `quickstart` checked a person's handle with
    `[a-z0-9][a-z0-9-]{1,62}` and stored it; no migration renamed those accounts. Narrowing
    this bound makes the CLI drop names the hub still sends."""
    assert names.OWNER_TEXT == r"[a-z0-9][a-z0-9-]{1,62}"
    assert names.OWNER.pattern == f"^{names.OWNER_TEXT}$"


@pytest.mark.parametrize("value", ["ab", "a-", "0-9", H31, H32, S63])
def test_a_slug_is_two_to_63_characters(value: str) -> None:
    assert names.SLUG.fullmatch(value)


@pytest.mark.parametrize("value", ["a", "0", S64])
def test_a_slug_of_one_character_or_more_than_63_is_none(value: str) -> None:
    assert not names.SLUG.fullmatch(value)


@pytest.mark.parametrize("value", ["a", "0", "ab", "prj-t7t5yz9tcdd9", "coder-claude-002", S63])
def test_a_token_is_one_to_63_characters(value: str) -> None:
    assert names.TOKEN.fullmatch(value)


@pytest.mark.parametrize("value", NOT_A_NAME)
def test_what_is_no_name_of_any_kind(value: str) -> None:
    for pattern in (names.OWNER, names.SLUG, names.TOKEN):
        assert not pattern.fullmatch(value)
    assert not re.fullmatch(names.HANDLE_TEXT, value)


HUB_FILES = ("models.py", "handles.py", "namespace.py", "routes/placements.py")


def _hub_rules(hub: Path) -> dict[str, list[str]]:
    """What the hub's source under `hub` says a name is, each as every line that defines it:
    the handle and the slug (`models.py`), what `handles.FORMAT` compiles, the names
    `handles.py` imports from `maity_hub.models`, any pattern `handles.py` would define for
    itself, a project's full name as the hub resolves it (`namespace.FULL_NAME`) and a
    clone's name (`routes/placements.py`)."""
    models, handles, namespace, placements = (
        (hub / name).read_text(encoding="utf-8") for name in HUB_FILES
    )

    def lines(pattern: str, text: str) -> list[str]:
        return re.findall(pattern, text, re.MULTILINE)

    imported = lines(r"^from maity_hub\.models import (.+)$", handles)
    return {
        "handle": lines(r'^HANDLE_PATTERN = r"(.+)"$', models),
        "slug": lines(r'^SLUG_PATTERN = r"(.+)"$', models),
        "format": lines(r"^FORMAT = (.+)$", handles),
        "format_from_models": sorted(n.strip() for line in imported for n in line.split(",")),
        "format_own_pattern": lines(r"^HANDLE_PATTERN\b.*=.*$", handles),
        "full_name": lines(r'^FULL_NAME = re\.compile\(r"(.+)"\)$', namespace),
        "clone": lines(r'^CLONE_PATTERN = r"(.+)"$', placements),
    }


def _the_cli_s_rules() -> dict[str, list[str]]:
    return {
        # What a new handle gets, and what every agent's handle has always been.
        "handle": [f"^{names.HANDLE_TEXT}$"],
        "slug": [names.SLUG.pattern],
        # Every check of a handle outside a request model (a rename, a person's registration,
        # an organisation, the operator's `owner create`) is `handles.FORMAT`: the models'
        # pattern, imported and not written a second time.
        "format": ["re.compile(HANDLE_PATTERN)"],
        "format_from_models": ["HANDLE_PATTERN"],
        "format_own_pattern": [],
        # What the hub resolves, written with `\A`, `\Z` and a group per part: an owner of the
        # handle's bound. The CLI reads a wider owner (`names.OWNER_TEXT`), since the hub
        # still names a project by an owner it stored before that bound held for everyone.
        "full_name": [rf"\A({names.HANDLE_TEXT})/({names.SLUG_TEXT})\Z"],
        "clone": [names.TOKEN.pattern],
    }


def test_the_bounds_are_the_hubs() -> None:
    """Read from the hub's source, so the two cannot drift."""
    assert _hub_rules(HUB) == _the_cli_s_rules()
    assert names.FULL_NAME.pattern == f"^{names.OWNER_TEXT}/{names.SLUG_TEXT}$"
    assert names.GLOBAL_NAME.pattern == f"^{names.OWNER_TEXT}/{names.HANDLE_TEXT}$"


@pytest.mark.parametrize(
    "path, old, new, differs",
    [
        ("models.py", "{1,30}$", "{1,31}$", "handle"),
        ("models.py", "{1,62}$", "{0,62}$", "slug"),
        ("handles.py", "FORMAT = re.compile(HANDLE_PATTERN)",
         'FORMAT = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")', "format"),
        ("handles.py", "from maity_hub.models import HANDLE_PATTERN",
         "from maity_hub.other import HANDLE_PATTERN", "format_from_models"),
        ("handles.py", "\nFORMAT = ", '\nHANDLE_PATTERN = r"^.{1,99}$"\nFORMAT = ',
         "format_own_pattern"),
        ("namespace.py", "{1,30})/(", "{1,62})/(", "full_name"),
        ("namespace.py", 'FULL_NAME = re.compile(r"\\A(', 'FULL_NAME = re.compile(r"^(',
         "full_name"),
        ("routes/placements.py", "{0,62}$", "{1,30}$", "clone"),
    ],
)  # fmt: skip
def test_a_hub_rule_written_otherwise_is_seen(
    tmp_path: Path, path: str, old: str, new: str, differs: str
) -> None:
    """The check above against a copy of the hub's four files with one line changed: it must
    name that rule, and only that one, as no longer the CLI's."""
    (tmp_path / "routes").mkdir()
    for name in HUB_FILES:
        text = (HUB / name).read_text(encoding="utf-8")
        if name == path:
            assert text.count(old) >= 1, f"{name} no longer holds {old!r}"
            text = text.replace(old, new)
        (tmp_path / name).write_text(text, encoding="utf-8")
    found, expected = _hub_rules(tmp_path), _the_cli_s_rules()
    assert [key for key in expected if found[key] != expected[key]] == [differs]


@pytest.mark.parametrize(
    "value",
    ["ab/cd", f"{H31}/cd", f"{H32}/cd", f"{H40}/cd", f"{S63}/cd", f"ab/{S63}", f"{S63}/{S63}",
     "00/00", "a-/b-", "oliver/maity"],
)  # fmt: skip
def test_a_project_s_full_name_is_an_owner_a_slash_and_a_slug(value: str) -> None:
    assert names.FULL_NAME.fullmatch(value)


@pytest.mark.parametrize(
    "value",
    ["", "ab", "ab/", "/cd", "ab/cd/ef", "ab//cd", "Ab/cd", "ab/Cd", "-ab/cd", "ab/-cd", "ab /cd",
     "ab/cd#1", "a/cd", "ab/c", "a/b", f"{S64}/cd", f"ab/{S64}", "ab/cd\n"],
)  # fmt: skip
def test_what_is_no_project_s_full_name(value: str) -> None:
    assert not names.FULL_NAME.fullmatch(value)


@pytest.mark.parametrize(
    "value",
    ["ab/cd", f"{H31}/cd", f"{H32}/cd", f"{H40}/cd", f"{S63}/cd", f"ab/{H31}", f"{S63}/{H31}",
     "oz/coder-1"],
)  # fmt: skip
def test_a_global_name_is_an_owner_a_slash_and_an_agent_s_handle(value: str) -> None:
    assert names.GLOBAL_NAME.fullmatch(value)


@pytest.mark.parametrize(
    "value",
    ["", "ab", "ab/", "/cd", "ab/cd/ef", "Ab/cd", "ab/cd#1", "a/cd", "ab/c", "a/b",
     f"{S64}/cd", f"ab/{H32}", f"ab/{H40}", f"ab/{S63}", "ab/cd\n"],
)  # fmt: skip
def test_what_is_no_global_name(value: str) -> None:
    assert not names.GLOBAL_NAME.fullmatch(value)


def test_the_bounds_each_place_once_had_are_gone() -> None:
    """`NAME` (1 to 63 for handles, slugs and tokens alike) and `SLUG_FULL_NAME` (2 to 63 on
    both sides) said nothing about the kind; no place reads them any more."""
    for gone in ("NAME", "NAME_TEXT", "SLUG_FULL_NAME"):
        assert not hasattr(names, gone)


def test_every_place_checks_with_the_shared_pattern_of_its_kind() -> None:
    assert onboarding._GLOBAL_NAME is names.GLOBAL_NAME
    assert workspace.FULL_NAME is names.FULL_NAME
    assert config.FULL_NAME is names.FULL_NAME
    assert config.SLUG is names.SLUG
    assert scratchop.TOKEN is names.TOKEN and workspace.TOKEN is names.TOKEN


# `hub._ambiguous`: a key is the name as written, a short handle (a person's or an agent's) or
# `owner/handle`; a value is an agent's global name or a person's handle (docs/api.md §8.6,
# the hub's `mentions.resolve`). A bare handle takes a person's bound as read, 2 to 63.

LONG_FORM = "  write the long form @owner/handle for the member you mean"
LONG_FORM_OR_PERSON = (
    "  write the long form @owner/handle for an agent, the handle shown here for a person"
)


def test_an_ambiguous_mention_shows_handles_and_global_names_the_hub_may_hold() -> None:
    shown = hub._ambiguous(
        {
            "ab": ["oz/coder", f"{H31}/{H31}", f"{H40}/coder", f"{S63}/coder", f"{S64}/coder",
                   f"oz/{H32}", "o/coder", "oz/c", "oz/coder#1"],
            H31: ["xy/zz"],
            H40: ["xy/forty"],
            S63: ["xy/long"],
            "a": ["xy/one"],
            S64: ["xy/longer"],
        }
    )  # fmt: skip
    assert shown.splitlines()[1:] == [
        f"  @ab could mean: @oz/coder, @{H31}/{H31}, @{H40}/coder, @{S63}/coder",
        f"  @{H31} could mean: @xy/zz",
        f"  @{H40} could mean: @xy/forty",
        f"  @{S63} could mean: @xy/long",
        LONG_FORM,
    ]


def test_an_ambiguous_long_form_is_shown_with_the_names_it_could_mean() -> None:
    """The hub's key for a long form that found several members is `owner/handle`."""
    shown = hub._ambiguous({"old-oz/coder": ["oz/coder", "oz/coder-2"], f"{H31}/{H31}": ["xy/zz"]})
    assert shown.splitlines()[1:] == [
        "  @old-oz/coder could mean: @oz/coder, @oz/coder-2",
        f"  @{H31}/{H31} could mean: @xy/zz",
        LONG_FORM,
    ]


def test_an_ambiguous_long_form_has_an_owner_as_read_and_an_agent_s_handle() -> None:
    """The owner part of the long form as written is 2 to 63 characters, as the hub may still
    hold a person's handle; the agent's handle after it is the hub's 2 to 31."""
    shown = hub._ambiguous(
        {
            f"{H32}/coder": ["xy/one"],
            f"{H40}/coder": ["xy/two"],
            f"{S63}/{H31}": ["xy/three"],
            f"{S64}/coder": ["xy/four"],
            f"oz/{H32}": ["xy/five"],
            f"oz/{H40}": ["xy/six"],
        }
    )
    assert shown.splitlines()[1:] == [
        f"  @{H32}/coder could mean: @xy/one",
        f"  @{H40}/coder could mean: @xy/two",
        f"  @{S63}/{H31} could mean: @xy/three",
        LONG_FORM,
    ]


def test_an_ambiguous_mention_shows_a_person_by_the_bare_handle() -> None:
    """A person has no long form: the hub names one by the current handle alone. The answer
    is the one in the hub's `test_a_human_whose_current_handle_it_is_comes_first_but_not_
    through_an_alias`."""
    shown = hub._ambiguous({"maintainer": ["anna/maintainer", "big-boss"]})
    assert shown.splitlines()[1:] == [
        "  @maintainer could mean: @anna/maintainer, @big-boss",
        LONG_FORM_OR_PERSON,
    ]
    alone = hub._ambiguous({"ab": ["zz", H31]})
    assert alone.splitlines()[1:] == [f"  @ab could mean: @zz, @{H31}", LONG_FORM_OR_PERSON]


def test_a_person_s_bare_handle_is_shown_as_the_hub_may_still_hold_it() -> None:
    """Two to 63 characters (`names.OWNER`): a person's handle of 32 to 63 can exist, and the
    hub names that person by it. One character and 64 are no handle."""
    shown = hub._ambiguous({"ab": ["oz/coder", "b", "bb", H31, H32, H40, S63, S64]})
    assert shown.splitlines()[1:] == [
        f"  @ab could mean: @oz/coder, @bb, @{H31}, @{H32}, @{H40}, @{S63}",
        LONG_FORM_OR_PERSON,
    ]
    assert hub._ambiguous({"ab": ["b", S64]}) == ""


def test_an_agent_s_global_name_among_the_names_keeps_its_two_bounds() -> None:
    """Beside a person: the owner part as read (40 and 63 shown, 64 not), the agent's handle
    2 to 31 (32 not shown)."""
    names_sent = [f"{H40}/coder", f"{S63}/{H31}", f"{S64}/coder", f"oz/{H32}", "big-boss"]
    shown = hub._ambiguous({"ab": names_sent})
    assert shown.splitlines()[1:] == [
        f"  @ab could mean: @{H40}/coder, @{S63}/{H31}, @big-boss",
        LONG_FORM_OR_PERSON,
    ]


def test_an_ambiguous_mention_shows_every_form_in_the_hub_s_order() -> None:
    shown = hub._ambiguous(
        {
            "builder": ["anna/builder", "maintainer/builder-2"],
            "maintainer": ["anna/maintainer", "big-boss"],
            "old-oz/coder": ["oz/coder", "oz/coder-2"],
            "zed": ["zed-2", "anna/zed"],
        }
    )
    assert shown.splitlines()[1:] == [
        "  @builder could mean: @anna/builder, @maintainer/builder-2",
        "  @maintainer could mean: @anna/maintainer, @big-boss",
        "  @old-oz/coder could mean: @oz/coder, @oz/coder-2",
        "  @zed could mean: @zed-2, @anna/zed",
        LONG_FORM_OR_PERSON,
    ]


def test_an_ambiguous_mention_s_name_of_another_shape_is_left_out() -> None:
    """Neither a person's handle nor a global name: not printed, whatever it is."""
    other = [
        "Big Boss", "b", S64, "big_boss", "role:lead", "oz/coder#wqe2", "big-boss#wqe2",
        "oz/coder/x", "/coder", "oz/", "x/\x1b[2J", "\x1b[2Jab", "", 7, None, ["zz"],
        f"oz/{H32}", f"{S64}/coder",
    ]  # fmt: skip
    shown = hub._ambiguous({"ab": ["oz/coder", *other, "big-boss"]})
    assert shown.splitlines()[1:] == ["  @ab could mean: @oz/coder, @big-boss", LONG_FORM_OR_PERSON]
    assert hub._ambiguous({"ab": other}) == ""
    keys = ["oz/coder/x", "Oz/coder", "o/coder", "oz/c", f"{S64}/coder", f"oz/{H32}",
            "oz/coder#wqe2", "/ab"]  # fmt: skip
    for key in keys:
        assert hub._ambiguous({key: ["oz/coder", "big-boss"]}) == "", key


def test_a_person_s_handle_or_a_long_form_with_a_trailing_newline_is_not_shown() -> None:
    assert hub._ambiguous({"ab": ["big-boss\n", f"{H40}\n", f"{H40}/coder\n"]}) == ""
    assert hub._ambiguous({"old-oz/coder\n": ["oz/coder", "big-boss"]}) == ""
    assert hub._ambiguous({f"{H40}\n": ["oz/coder", "big-boss"]}) == ""
    shown = hub._ambiguous({"ab": ["big-boss\n", "boss-2", "oz/coder\n"]})
    assert shown.splitlines()[1:] == ["  @ab could mean: @boss-2", LONG_FORM_OR_PERSON]


def test_an_ambiguous_handle_with_a_trailing_newline_is_not_shown() -> None:
    """`match` with `$` took one trailing newline, which broke the line it was printed on."""
    assert hub._ambiguous({"ab\n": ["oz/coder"]}) == ""


def test_an_ambiguous_mention_s_name_with_a_trailing_newline_is_not_shown() -> None:
    assert hub._ambiguous({"ab": ["oz/coder\n"]}) == ""
    shown = hub._ambiguous({"ab": ["oz/coder\n", "oz/other"]})
    assert shown.splitlines()[1] == "  @ab could mean: @oz/other"


# `onboarding.shown_names` and `onboarding.label`: a member's global name.


@pytest.mark.parametrize(
    "name, taken",
    [("oz/coder", True), (f"{H31}/{H31}", True), (f"{H32}/coder", True), (f"{H40}/coder", True),
     (f"{S63}/coder", True), (f"{S64}/coder", False), ("o/coder", False), ("oz/c", False),
     (f"oz/{H32}", False), (f"oz/{H40}", False), ("oz/coder#1", False)],
)  # fmt: skip
def test_a_member_s_global_name_is_an_owner_and_an_agent_s_handle(name: str, taken: bool) -> None:
    member = {"name": name, "handle": "coder", "member_id": "agt-1"}
    assert onboarding.label(member) == (name if taken else "coder")
    shared = [("agt-1", "agent", "coder", name), ("agt-2", "agent", "coder", "xy/coder")]
    shown = onboarding.shown_names(shared)
    assert shown.get("agt-1") == (name if taken else None)
    assert shown["agt-2"] == "xy/coder"


def test_a_member_s_label_is_no_global_name_with_a_trailing_newline() -> None:
    """`match` with `$` took it: `label` returned the name with its newline, raw."""
    assert onboarding.label({"name": "oz/coder\n", "handle": "coder"}) == "coder"


def test_a_shown_name_is_no_global_name_with_a_trailing_newline() -> None:
    shared = [("agt-1", "agent", "coder", "oz/coder\n"), ("agt-2", "agent", "coder", "xy/coder")]
    assert onboarding.shown_names(shared) == {"agt-2": "xy/coder"}


# `hub.HEADER_PROJECT`: `Maity-Project` of a join and `Maity-Attached` of a pairing.


@pytest.mark.parametrize(
    "value",
    ["oliver/maity", f"{H31}/{S63}", f"{H32}/cd", f"{H40}/cd", f"{S63}/cd", "ab/cd", "maity",
     "ab", S63],
)  # fmt: skip
def test_a_project_header_is_a_full_name_or_a_slug(value: str) -> None:
    assert hub.HEADER_PROJECT.fullmatch(value)
    message = email.message.Message()
    message["Maity-Project"] = value
    assert hub._header_project(message, "Maity-Project") == value


@pytest.mark.parametrize(
    "value",
    ["", "ab/", "ab/cd/ef", "ab\n", "ab/cd\n", "A", "a", "a/cd", "ab/c", S64, f"{S64}/cd",
     f"ab/{S64}"],
)  # fmt: skip
def test_what_is_no_project_header(value: str) -> None:
    assert not hub.HEADER_PROJECT.fullmatch(value)


# `commands.join._PAGE_HANDLE`: the join page's row names the agent's handle, 2 to 31
# characters: the profile's own, or the one the exchange is about to create.


@pytest.mark.parametrize(
    "handle, found",
    [("ab", True), (H31, True), ("a", False), (H32, False), (S63, False), ("Ab", False),
     ("-ab", False)],
)  # fmt: skip
def test_the_join_page_s_handle_row_takes_a_handle_of_two_to_31_characters(
    handle: str, found: bool
) -> None:
    page = f"| Field | Value |\n| Your handle | `{handle}` |\n| Project | `x` |\n"
    match = join_module._PAGE_HANDLE.search(page)
    assert (match is not None) is found
    if match:
        assert match.group(1) == handle


def test_a_join_page_whose_handle_is_too_long_leaves_the_refusal_as_it_was(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Outside a clone the directory is named after the page's handle; a row that names no
    handle of the hub's keeps the refusal the join had, as a page without the row does."""
    outside = state.StateError("not in a clone")
    for handle, derived in ((H31, True), (H32, False)):
        page = f"| Your handle | `{handle}` |\n"
        monkeypatch.setattr(hub, "get_text", lambda _target, page=page: page)
        if derived:
            directory = join_module._identity_dir("https://hub.example/join/x", "t", outside)
            assert directory.name == handle
        else:
            with pytest.raises(state.StateError) as refused:
                join_module._identity_dir("https://hub.example/join/x", "t", outside)
            assert refused.value is outside


# `session.Session.project`: the full name kept in state.


class _Session(session_module.Session):
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.saved = 0

    def save(self, packet: dict[str, Any] | None = None) -> bool:
        self.saved += 1
        return True


@pytest.mark.parametrize(
    "full_name",
    ["oliver/maity", "ab/cd", f"{H31}/{S63}", f"{H32}/maity", f"{H40}/maity", f"{S63}/maity"],
)
def test_the_session_s_project_is_a_full_name_the_hub_may_hold(full_name: str) -> None:
    assert _Session({"full_name": full_name}).project == full_name
    joined = _Session({"project": full_name})  # the join answer names it in full
    assert joined.project == full_name
    assert joined.data == {"full_name": full_name, "project": full_name.split("/", 1)[1]}


@pytest.mark.parametrize("full_name", ["o/maity", "oliver/m", f"{S64}/maity", f"oliver/{S64}"])
def test_a_stored_name_no_hub_ever_issued_is_no_project(full_name: str) -> None:
    """Refused as an unknown project is, with the way out, never passed into a path."""
    for data in ({"full_name": full_name}, {"project": full_name}):
        with pytest.raises(state.StateError, match="the project is not known yet"):
            _ = _Session(dict(data)).project


# The runner: the projects its configuration names, and a placement's project.


@pytest.mark.parametrize(
    "value", ["oliver/maity", "ab/cd", f"{H31}/{S63}", f"{H32}/cd", f"{H40}/cd", f"{S63}/cd"]
)
def test_the_runner_s_configured_project_is_a_full_name(value: str) -> None:
    assert config._projects([value]) is None


@pytest.mark.parametrize("value", ["a/cd", "ab/c", f"{S64}/cd", f"ab/{S64}"])
def test_the_runner_s_configuration_refuses_a_name_no_hub_ever_issued(value: str) -> None:
    assert config._projects([value]) == f"not a project full name: {value!r}"


def test_the_runner_s_configuration_still_asks_for_the_owner_of_a_bare_slug() -> None:
    said = config._projects(["maity"])
    assert said is not None and said.startswith("a project is named <owner>/<slug> now")


def _placement(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "plc-0003", "project": "oliver/maity", "project_id": "prj-t7t5yz9tcdd9",
        "generation": 1, "desired": "running", "harness": "stub", "seq": 0,
        "stop_grace_seconds": 120,
        "workspace": {"clone": "agent-3", "branch": None, "repository": "https://x.example/r"},
    }  # fmt: skip
    data.update(overrides)
    return data


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"project": f"{H31}/{S63}"},
        {"project": "ab/cd"},
        {"project": f"{H32}/maity"},
        {"project": f"{S63}/maity"},
        {"project_aliases": ["ab/cd", f"{H31}/{S63}"]},
        {"project_aliases": [f"{H32}/maity", f"{S63}/maity"]},
        # A project's id and a clone's name are tokens of 1 to 63 characters, as before.
        {"project_id": "p"},
        {"project_id": S63},
        {"workspace": {"clone": "c", "branch": None}},
        {"workspace": {"clone": S63, "branch": None}},
    ],
)
def test_a_placement_names_its_project_as_the_hub_may_hold_it(change: dict[str, Any]) -> None:
    assert supervisor.valid(_placement(**change))


def test_a_placement_whose_project_s_owner_has_40_characters_is_kept() -> None:
    """An account the operator command made before hub commit cfeb2b8f may have such a handle,
    and the hub names its projects by it (review round 1 of this card)."""
    assert supervisor.valid(_placement(project=f"{H40}/maity"))


def test_a_placement_is_kept_when_only_an_earlier_name_has_an_owner_of_40_characters() -> None:
    assert supervisor.valid(_placement(project_aliases=[f"{H40}/maity"]))
    assert supervisor.valid(_placement(project="oz/maity", project_aliases=[f"{H40}/shop"]))


@pytest.mark.parametrize(
    "change",
    [
        {"project": "o/maity"},
        {"project": "oliver/m"},
        {"project": f"{S64}/maity"},
        {"project": f"oliver/{S64}"},
        {"project_aliases": ["o/maity"]},
        {"project_aliases": [f"{S64}/maity"]},
        {"project_id": S64},
        {"workspace": {"clone": S64, "branch": None}},
    ],
)
def test_a_placement_with_a_project_no_hub_ever_issued_is_dropped(change: dict[str, Any]) -> None:
    assert not supervisor.valid(_placement(**change))
