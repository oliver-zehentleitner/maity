"""The shapes in `maity.names` are the hub's, one bound per kind, and each place that checks a
name takes the kind that arrives there and the whole string (tsk-78pg4qz00d6t; the patterns
moved to one module in tsk-egaycsbdwmeq)."""

from __future__ import annotations

import email.message
import re
from pathlib import Path
from typing import Any

import pytest
from maity_runner import config, supervisor, workspace

from maity import cli, hub, names, onboarding, state
from maity.runner import scratchop

REPO = Path(names.__file__).resolve().parents[3]
HUB = REPO / "hub" / "src" / "maity_hub"
# The longest handle (31) and slug or token (63), and one character more than each.
H31, H32 = "a" * 31, "a" * 32
S63, S64 = "a" * 63, "a" * 64

NOT_A_NAME = ["", "-a", "-ab", "A", "Ab", "a_b", "a.b", "a b", "a/b", "ab/cd", "ä", "äb", S64]


@pytest.mark.parametrize("value", ["ab", "a-", "0-9", "a-b", H31])
def test_a_handle_is_two_to_31_characters(value: str) -> None:
    assert names.HANDLE.fullmatch(value)


@pytest.mark.parametrize("value", ["a", "0", H32, S63])
def test_a_handle_of_one_character_or_more_than_31_is_none(value: str) -> None:
    assert not names.HANDLE.fullmatch(value)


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
    for pattern in (names.HANDLE, names.SLUG, names.TOKEN):
        assert not pattern.fullmatch(value)


def _hub_pattern(path: str, name: str) -> list[str]:
    text = (HUB / path).read_text(encoding="utf-8")
    return re.findall(rf'^{name} = r"(.+)"$', text, re.MULTILINE)


def test_the_bounds_are_the_hubs() -> None:
    """Read from the hub's source, so the two cannot drift: the handle and the slug
    (`models.py`), what a rename takes (`handles.FORMAT`), a clone's name
    (`routes/placements.py`) and a project's full name as the hub resolves it
    (`namespace.FULL_NAME`, written with `\\A`, `\\Z` and a group per part)."""
    assert _hub_pattern("models.py", "HANDLE_PATTERN") == [names.HANDLE.pattern]
    assert _hub_pattern("models.py", "SLUG_PATTERN") == [names.SLUG.pattern]
    assert _hub_pattern("routes/placements.py", "CLONE_PATTERN") == [names.TOKEN.pattern]
    handles = (HUB / "handles.py").read_text(encoding="utf-8")
    assert f'FORMAT = re.compile(r"{names.HANDLE.pattern}")' in handles
    namespace = (HUB / "namespace.py").read_text(encoding="utf-8")
    resolved = rf"\A({names.HANDLE_TEXT})/({names.SLUG_TEXT})\Z"
    assert f'FULL_NAME = re.compile(r"{resolved}")' in namespace
    assert names.FULL_NAME.pattern == f"^{names.HANDLE_TEXT}/{names.SLUG_TEXT}$"
    assert names.GLOBAL_NAME.pattern == f"^{names.HANDLE_TEXT}/{names.HANDLE_TEXT}$"


@pytest.mark.parametrize(
    "value", ["ab/cd", f"{H31}/cd", f"ab/{S63}", f"{H31}/{S63}", "00/00", "a-/b-", "oliver/maity"]
)
def test_a_project_s_full_name_is_a_handle_a_slash_and_a_slug(value: str) -> None:
    assert names.FULL_NAME.fullmatch(value)


@pytest.mark.parametrize(
    "value",
    ["", "ab", "ab/", "/cd", "ab/cd/ef", "ab//cd", "Ab/cd", "ab/Cd", "-ab/cd", "ab/-cd", "ab /cd",
     "ab/cd#1", "a/cd", "ab/c", "a/b", f"{H32}/cd", f"ab/{S64}", "ab/cd\n"],
)  # fmt: skip
def test_what_is_no_project_s_full_name(value: str) -> None:
    assert not names.FULL_NAME.fullmatch(value)


@pytest.mark.parametrize("value", ["ab/cd", f"{H31}/cd", f"ab/{H31}", f"{H31}/{H31}", "oz/coder-1"])
def test_a_global_name_is_two_handles_and_a_slash(value: str) -> None:
    assert names.GLOBAL_NAME.fullmatch(value)


@pytest.mark.parametrize(
    "value",
    ["", "ab", "ab/", "/cd", "ab/cd/ef", "Ab/cd", "ab/cd#1", "a/cd", "ab/c", "a/b",
     f"{H32}/cd", f"ab/{H32}", f"ab/{S63}", "ab/cd\n"],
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


# `hub._ambiguous`: the keys are short handles, the values agents' global names.


def test_an_ambiguous_mention_shows_handles_and_global_names_of_the_hub_s_bounds() -> None:
    shown = hub._ambiguous(
        {
            "ab": ["oz/coder", f"{H31}/{H31}", f"{H32}/coder", f"oz/{H32}", "o/coder", "oz/c",
                   "oz/coder#1"],
            H31: ["xy/zz"],
            "a": ["xy/one"],
            H32: ["xy/long"],
        }
    )  # fmt: skip
    assert shown.splitlines()[1:] == [
        f"  @ab could mean: @oz/coder, @{H31}/{H31}",
        f"  @{H31} could mean: @xy/zz",
        "  write the long form @owner/handle for the member you mean",
    ]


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
    [("oz/coder", True), (f"{H31}/{H31}", True), ("o/coder", False), ("oz/c", False),
     (f"{H32}/coder", False), (f"oz/{H32}", False), ("oz/coder#1", False)],
)  # fmt: skip
def test_a_member_s_global_name_is_two_handles_of_the_hub_s_bounds(name: str, taken: bool) -> None:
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


@pytest.mark.parametrize("value", ["oliver/maity", f"{H31}/{S63}", "ab/cd", "maity", "ab", S63])
def test_a_project_header_is_a_full_name_or_a_slug(value: str) -> None:
    assert hub.HEADER_PROJECT.fullmatch(value)
    message = email.message.Message()
    message["Maity-Project"] = value
    assert hub._header_project(message, "Maity-Project") == value


@pytest.mark.parametrize(
    "value",
    ["", "ab/", "ab/cd/ef", "ab\n", "ab/cd\n", "A", "a", "a/cd", "ab/c", S64, f"{H32}/cd",
     f"{S63}/cd", f"ab/{S64}"],
)  # fmt: skip
def test_what_is_no_project_header(value: str) -> None:
    assert not hub.HEADER_PROJECT.fullmatch(value)


# `cli._PAGE_HANDLE`: the join page's row names the agent's handle.


@pytest.mark.parametrize(
    "handle, found",
    [("ab", True), (H31, True), ("a", False), (H32, False), (S63, False), ("Ab", False),
     ("-ab", False)],
)  # fmt: skip
def test_the_join_page_s_handle_row_takes_a_handle_of_two_to_31_characters(
    handle: str, found: bool
) -> None:
    page = f"| Field | Value |\n| Your handle | `{handle}` |\n| Project | `x` |\n"
    match = cli._PAGE_HANDLE.search(page)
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
            directory = cli._identity_dir("https://hub.example/join/x", "t", outside)
            assert directory.name == handle
        else:
            with pytest.raises(state.StateError) as refused:
                cli._identity_dir("https://hub.example/join/x", "t", outside)
            assert refused.value is outside


# `cli.Session.project`: the full name kept in state.


class _Session(cli.Session):
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.saved = 0

    def save(self, packet: dict[str, Any] | None = None) -> bool:
        self.saved += 1
        return True


@pytest.mark.parametrize("full_name", ["oliver/maity", "ab/cd", f"{H31}/{S63}"])
def test_the_session_s_project_is_a_full_name_of_the_hub_s_bounds(full_name: str) -> None:
    assert _Session({"full_name": full_name}).project == full_name
    joined = _Session({"project": full_name})  # the join answer names it in full
    assert joined.project == full_name
    assert joined.data == {"full_name": full_name, "project": full_name.split("/", 1)[1]}


@pytest.mark.parametrize("full_name", ["o/maity", "oliver/m", f"{H32}/maity", f"oliver/{S64}"])
def test_a_stored_name_the_hub_never_issues_is_no_project(full_name: str) -> None:
    """Refused as an unknown project is, with the way out, never passed into a path."""
    for data in ({"full_name": full_name}, {"project": full_name}):
        with pytest.raises(state.StateError, match="the project is not known yet"):
            _ = _Session(dict(data)).project


# The runner: the projects its configuration names, and a placement's project.


@pytest.mark.parametrize("value", ["oliver/maity", "ab/cd", f"{H31}/{S63}"])
def test_the_runner_s_configured_project_is_a_full_name(value: str) -> None:
    assert config._projects([value]) is None


@pytest.mark.parametrize("value", ["a/cd", "ab/c", f"{H32}/cd", f"{S63}/cd", f"ab/{S64}"])
def test_the_runner_s_configuration_refuses_a_name_the_hub_never_issues(value: str) -> None:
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
        {"project_aliases": ["ab/cd", f"{H31}/{S63}"]},
        # A project's id and a clone's name are tokens of 1 to 63 characters, as before.
        {"project_id": "p"},
        {"project_id": S63},
        {"workspace": {"clone": "c", "branch": None}},
        {"workspace": {"clone": S63, "branch": None}},
    ],
)
def test_a_placement_names_its_project_in_the_hub_s_bounds(change: dict[str, Any]) -> None:
    assert supervisor.valid(_placement(**change))


@pytest.mark.parametrize(
    "change",
    [
        {"project": "o/maity"},
        {"project": "oliver/m"},
        {"project": f"{H32}/maity"},
        {"project": f"oliver/{S64}"},
        {"project_aliases": ["o/maity"]},
        {"project_aliases": [f"{H32}/maity"]},
        {"project_id": S64},
        {"workspace": {"clone": S64, "branch": None}},
    ],
)
def test_a_placement_with_a_project_the_hub_never_issues_is_dropped(change: dict[str, Any]) -> None:
    assert not supervisor.valid(_placement(**change))
