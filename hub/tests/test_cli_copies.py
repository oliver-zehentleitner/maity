"""The CLI's copies of the hub's ids, listed values and name rules, held to the hub's own
definitions from the hub's side (hub/context/testing.md, the entry on the CLI's copies).

`cli/src/maity/approvedhead.py` and `cli/src/maity/names.py` each write down what the hub
defines: the CLI is another package and imports nothing of the hub. The CLI's tests compare
the two by reading the hub's source (`cli/tests/test_approvedhead.py`,
`cli/tests/test_names.py`), and CI runs them only for a change under `cli/`. This file is the
same comparison where a change under `hub/` runs it: the hub's side is the imported object,
the CLI's side is read from its source, since the CLI is not installed where the hub's tests
run.

A comparison here is of what the CLI depends on, not only of a text or a set: a pattern with
its flags and with what the hub does with it, a value with the situation that gives it, an
id with the kind it goes with (the second review of #2845, seq 327676).

- `ROWS`: what is compared, the relation, the hub's side, the CLI's side. `EQUAL`: the same
  value; a pattern is its text and its flags (`shape`). `TAKES`: the CLI's pattern is the
  wider one on purpose and takes every example of the hub's side as a whole string; the
  examples are made by the hub (`ids.new_id`, each prefix with each character of the
  alphabet) or stand at the bounds of a pattern of the hub's, which is given with them and
  must take them too.
- `SITUATIONS`: what `approved_head.answer` gives for each situation of §11.7, against what
  the CLI works out again for that situation (`maity.approvedhead._valid`): the reason by
  the CLI's own constant, the card, the count, the head and whether approvals are listed.
- `CHECKS`: for each place where the hub checks a text the CLI checks again, texts that a
  looser check would let through (another case, a trailing line break, a blank, digits
  outside ASCII): whatever the hub's own check takes, the CLI's pattern takes.
- What the hub puts into an answer where it filters (`observed`, `pr_in_range`,
  `Approval.shown`), and one answer of the read itself, from a project with a card, a pull
  request and an agent's and a human's approval, held place by place to the CLI's constants.
"""

from __future__ import annotations

import ast
import inspect
import re
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import pytest
from pydantic import Field, TypeAdapter, ValidationError
from sqlalchemy import Engine

from maity_hub import (
    approved_head,
    cards,
    forge,
    handles,
    ids,
    models,
    namespace,
    own_approvals,
    policy,
    reviews,
)
from maity_hub.approved_head import Approval
from maity_hub.errors import ApiError
from maity_hub.routes import placements, tasks
from tests import flow
from tests.conftest import ClientFactory
from tests.test_approved_head import Team, _observe, _read, _review
from tests.test_probe import _report

CLI = Path(__file__).resolve().parents[2] / "cli"
# Only a tree without `cli/` at all skips (the tests copied out of the repository): in a
# checkout a file of the CLI's that moved fails the collection instead.
HERE = CLI.is_dir()
pytestmark = pytest.mark.skipif(not HERE, reason="no cli/ beside hub/: not the repository")

EQUAL, TAKES = "equal", "the cli takes all of the hub's"
# The flags that change what a pattern takes; a text pattern compiled without one is PLAIN.
FLAGS = re.IGNORECASE | re.ASCII | re.UNICODE | re.MULTILINE | re.DOTALL | re.VERBOSE | re.LOCALE
PLAIN = re.UNICODE


def shape(pattern: re.Pattern[str]) -> tuple[str, re.RegexFlag]:
    """A compiled pattern as what it takes: its text and its flags."""
    return pattern.pattern, re.RegexFlag(pattern.flags) & FLAGS


def _cli_source(module: str) -> tuple[Path, ast.Module]:
    path = CLI / "src" / "maity" / f"{module}.py"
    return path, ast.parse(path.read_text(encoding="utf-8"))


def cli_constants(module: str) -> dict[str, Any]:
    """The constants of `cli/src/maity/<module>.py`: every module-level `NAME = <expression>`
    with a name in capitals, the expression evaluated with `re` and the constants above it
    and nothing else. Nothing of the CLI is imported, and no statement of it runs."""
    path, tree = _cli_source(module)
    found: dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id.isupper():
                code = compile(ast.Expression(node.value), str(path), "eval")
                found[target.id] = eval(code, {"__builtins__": {}, "re": re}, found)
    return found


def _calls(function: Any, name: str) -> list[ast.Call]:
    tree = ast.parse(inspect.getsource(function))
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name
    ]


def _texts(node: ast.AST) -> set[str]:
    return {
        n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }


def card_entities() -> set[str]:
    """The entities a new card's id is made for: every name in the one `new_id(...)` call of
    `tasks.create_card` that picks the entity by the card's kind
    (`{"release": …, "contract": …}.get(body.kind, "task")`). The hub has no constant for
    it, so the call itself is read."""
    (call,) = [
        call for call in _calls(tasks.create_card, "new_id") if isinstance(call.args[0], ast.Call)
    ]
    return _texts(call)


def member_kinds() -> set[str]:
    """The kinds `own_approvals.latest_approves` gives a member: every text it assigns to
    `kind`. No constant either. Which kind goes with which id is not read here: the answer
    of the read itself shows it, below."""
    tree = ast.parse(inspect.getsource(own_approvals.latest_approves))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "kind" for target in node.targets
        ):
            found |= _texts(node.value)
    return found


def made(entity: str) -> list[str]:
    """Ids as the hub makes them for `entity`: `new_id` and `derived_id`, and the prefix
    with each character of the hub's alphabet at the hub's length."""
    found = [ids.new_id(entity) for _ in range(20)]
    found.append(ids.derived_id(entity, b"seed"))
    found += [f"{ids.PREFIXES[entity]}-{c * ids.RANDOM_LENGTH}" for c in ids.CROCKFORD]
    return found


SHA, OLD = "4a59187965ed2fca8c6ecb874d053823ba14ce91", "0" * 40
SEEN, MOVED = {"state": "open", "head_sha": SHA}, {"state": "open", "head_sha": OLD}
TWO = [Approval("agt-a", "agent", SHA, 5), Approval("hum-b", "human", SHA, 9)]
CARD = "tsk-1"
ONE_CARD, TWO_CARDS = [(CARD, SHA)], [(CARD, SHA), ("tsk-2", OLD)]

# What `approved_head.answer` is given (`needed`, the cards naming the pull request, the
# stored read, the approvals that count) and what the CLI works out again for that situation
# (`maity.approvedhead._valid`): the reason, by the name of the CLI's constant or the word
# its code writes, then the card, `counted`, `approved_head` and how many approvals are
# listed. `approved` is no reason: `reason` is null there.
SITUATIONS: list[tuple[str, tuple[int, Any, Any, Any], tuple[str, str | None, int, Any, int]]] = [
    ("off", (0, ONE_CARD, SEEN, TWO), ("OFF", CARD, 0, None, 0)),
    ("off, no card and nothing observed", (0, [], None, []), ("OFF", None, 0, None, 0)),
    ("off, two cards", (0, TWO_CARDS, SEEN, TWO), ("OFF", None, 0, None, 0)),
    ("no card", (2, [], SEEN, TWO), ("no_card", None, 0, None, 0)),
    ("no card, nothing observed", (2, [], None, []), ("no_card", None, 0, None, 0)),
    ("two cards", (2, TWO_CARDS, SEEN, TWO), ("several_cards", None, 0, None, 0)),
    ("two cards, nothing observed", (2, TWO_CARDS, None, []), ("several_cards", None, 0, None, 0)),
    ("nothing observed", (2, ONE_CARD, None, TWO), ("not_observed", CARD, 0, None, 2)),
    ("nothing observed, no approvals", (2, ONE_CARD, None, []), ("not_observed", CARD, 0, None, 0)),
    ("one approval short", (2, ONE_CARD, SEEN, TWO[:1]), ("not_approved", CARD, 1, None, 1)),
    ("no approvals", (2, ONE_CARD, SEEN, []), ("not_approved", CARD, 0, None, 0)),
    ("one approval, on another head than the observed", (2, ONE_CARD, MOVED, TWO[:1]),
     ("not_approved", CARD, 0, None, 1)),
    ("enough approvals", (2, ONE_CARD, SEEN, TWO), ("approved", CARD, 2, SHA, 2)),
    ("enough on an older head than the observed", (2, ONE_CARD, MOVED, TWO),
     ("approved", CARD, 2, SHA, 2)),
    ("more than enough", (1, ONE_CARD, SEEN, TWO), ("approved", CARD, 2, SHA, 2)),
]  # fmt: skip
ANSWERS = [approved_head.answer(7, *given) for _, given, _ in SITUATIONS]


def answer_reasons() -> set[str | None]:
    """Every `reason` the source of `approved_head.answer` writes, `None` among them: a
    reason the situations above do not reach is still found."""
    tree = ast.parse(inspect.getsource(approved_head.answer))
    found: set[str | None] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == "reason":
                    assert isinstance(value, ast.Constant), ast.dump(value)
                    assert value.value is None or isinstance(value.value, str), value.value
                    found.add(value.value)
    return found


A31, A63 = "a" * 31, "a" * 63
HEX = r"[0-9a-f]"
AROUND = ("(?<![0-9a-z-])", "(?![0-9a-z-])")  # what stands around a card id in a text
NAMES = ("OWNER", "SLUG", "TOKEN", "FULL_NAME", "GLOBAL_NAME")


def rows() -> list[tuple[str, str, Any, Any]]:
    a, n = cli_constants("approvedhead"), cli_constants("names")
    handle, slug = n["HANDLE_TEXT"], n["SLUG_TEXT"]
    of_cards, kinds = card_entities(), member_kinds()
    card_ids = [one for entity in sorted(of_cards) for one in made(entity)]
    return [
        # --- cli/src/maity/approvedhead.py ---
        ("the card prefixes", EQUAL, {ids.PREFIXES[e] for e in of_cards}, set(a["CARD_PREFIXES"])),
        ("no card prefix twice", EQUAL, len(of_cards), len(a["CARD_PREFIXES"])),
        # The hub's one pattern for a card id is the CLI's between the hub's two look-arounds.
        # The flags differ on purpose and are pinned on both sides: the hub finds an id in a
        # text in any case and lowers it (`forge.card_ids`); the CLI's is the lowered id
        # alone, ASCII. What the hub then gives out is held below (`card_ids`, the read).
        # Not held: without `re.ASCII` the hub's case fold also takes `ſ` and the Kelvin
        # sign in a text, so `card_ids` can give `tsk-aſb`, which the CLI's pattern refuses.
        # No answer of §11.7 carries it: `card` there is the stored card's id.
        ("the card id's pattern", EQUAL, forge._CARD_ID.pattern, a["CARD"].pattern.join(AROUND)),
        ("the card id's flags, the hub's: any case, in a text", EQUAL,
         shape(forge._CARD_ID)[1], re.IGNORECASE | re.UNICODE),
        ("the card id's flags, the cli's: the lowered id", EQUAL, re.ASCII, shape(a["CARD"])[1]),
        ("every card id the hub makes", TAKES, (forge._CARD_ID, card_ids), a["CARD"]),
        ("the kinds of a member that approves", EQUAL, kinds, set(a["KINDS"])),
        # The kind's word is the entity's in `ids.PREFIXES`; that an agent's id comes with
        # `agent` and a human's with `human` is held by the read's own answer, below.
        *(
            (f"every id the hub makes for a member of kind {kind}", TAKES, (None, made(kind)),
             a["KINDS"][kind])
            for kind in sorted(kinds)
        ),
        ("a head (a review's)", EQUAL, shape(reviews.HEAD), shape(a["HEAD"])),
        ("a head (a report's, compared whole)", EQUAL, shape(tasks.FULL_SHA), shape(a["HEAD"])),
        # Until hub commit 8695226d a report's head was checked with `tasks.SHA`, 7 to 64
        # hex, and such a report may still be stored; today `tasks._check_report` asks for a
        # full commit id (`FULL_SHA`) and `SHA` checks a checkpoint's head. The CLI's
        # `REPORT_HEAD` is that older, wider pattern, text and flags.
        ("a report's head as once stored", EQUAL, shape(tasks.SHA), shape(a["REPORT_HEAD"])),
        ("the bounds of that pattern", EQUAL, tasks.SHA.pattern, HEX + "{7,64}"),
        ("every head a report once carried", TAKES,
         (tasks.SHA, ["0" * 7, "abcdef1", SHA, "f" * 40, "ab" * 32, "9" * 64]), a["REPORT_HEAD"]),
        ("every head a report carries today", TAKES,
         (tasks.FULL_SHA, [SHA, OLD, "f" * 40]), a["REPORT_HEAD"]),
        ("the states of an observation", EQUAL, approved_head.STATES, a["STATES"]),
        ("a pull request's largest number", EQUAL, own_approvals.REVIEW_PR_MAX, a["INT_MAX"]),
        ("the largest head_approvals", EQUAL, policy.HEAD_APPROVALS_MAX, a["INT_MAX"]),
        ("the reasons, with off", EQUAL,
         {body["reason"] for body in ANSWERS} - {None}, {a["OFF"], *a["REASONS"]}),
        ("no reason the situations miss", EQUAL,
         answer_reasons(), {body["reason"] for body in ANSWERS}),
        *(
            (f"the answer's keys ({what})", EQUAL, set(body), set(a["ANSWER_KEYS"]))
            for (what, _, _), body in zip(SITUATIONS, ANSWERS, strict=True)
        ),
        ("the keys of an approval", EQUAL, set(TWO[0].shown()), set(a["APPROVAL_KEYS"])),
        # --- cli/src/maity/names.py ---
        # `models.*_PATTERN` and `CLONE_PATTERN` are texts a request model checks with; they
        # have no flags of their own, and what a model takes with one is held in CHECKS.
        ("a handle", EQUAL, models.HANDLE_PATTERN, f"^{handle}$"),
        ("a handle outside a request model", EQUAL, shape(handles.FORMAT), (f"^{handle}$", PLAIN)),
        ("a slug", EQUAL, (models.SLUG_PATTERN, PLAIN), shape(n["SLUG"])),
        ("a project's full name as resolved", EQUAL, shape(namespace.FULL_NAME),
         (rf"\A({handle})/({slug})\Z", PLAIN)),
        ("a clone's name", EQUAL, (placements.CLONE_PATTERN, PLAIN), shape(n["TOKEN"])),
        ("the cli's name patterns have no flag", EQUAL, {PLAIN}, {shape(n[k])[1] for k in NAMES}),
        # The CLI reads an owner of up to 63 characters (`names.OWNER_TEXT`), the hub issues
        # and resolves one of up to 31: wider on purpose, for owners stored before that bound.
        ("every handle is an owner as read", TAKES,
         (handles.FORMAT, ["ab", "0-", "a-b", A31]), n["OWNER"]),
        ("every full name the hub resolves", TAKES,
         (namespace.FULL_NAME, ["ab/cd", "0-/0-", f"{A31}/cd", f"ab/{A63}", f"{A31}/{A63}"]),
         n["FULL_NAME"]),
        ("every owner and agent's handle is a global name", TAKES,
         (re.compile(rf"{handles.FORMAT.pattern[1:-1]}/{handles.FORMAT.pattern[1:-1]}"),
          ["ab/cd", "0-/0-", f"{A31}/cd", f"ab/{A31}", f"{A31}/{A31}"]), n["GLOBAL_NAME"]),
    ]  # fmt: skip


ROWS = rows() if HERE else []


@pytest.mark.parametrize(
    ("relation", "hub", "cli"), [row[1:] for row in ROWS], ids=[row[0] for row in ROWS]
)
def test_the_clis_copy_is_held_to_the_hubs_definition(relation: str, hub: Any, cli: Any) -> None:
    """Each row of the table: the CLI's copy is the hub's value, or takes all of the hub's."""
    if relation == EQUAL:
        assert hub == cli
        return
    assert relation == TAKES
    pattern, examples = hub
    assert examples
    if pattern is not None:  # the examples are the hub's: its own pattern takes each whole
        assert [one for one in examples if not pattern.fullmatch(one)] == []
    assert [one for one in examples if not cli.fullmatch(one)] == []


# --- the situations of §11.7 ---


@pytest.mark.parametrize(
    ("given", "expected"), [row[1:] for row in SITUATIONS], ids=[row[0] for row in SITUATIONS]
)
def test_each_situation_gives_what_the_cli_works_out_for_it(
    given: tuple[int, Any, Any, Any], expected: tuple[str, str | None, int, Any, int]
) -> None:
    """Not the set of reasons but which situation gives which: `needed` 0 the CLI's `OFF`,
    whatever else stands; no card and several cards their two reasons, with no card, no
    reported head, no count and no approvals listed; nothing observed `not_observed`, the
    approvals listed and none counted; else `not_approved` with the count on the observed
    head, or the head with its count. The CLI refuses an answer that says anything else for
    its own `needed`, `card`, `observed` and `approvals` (`_valid`)."""
    a = cli_constants("approvedhead")
    word, card, counted, head, listed = expected
    reason = {"OFF": a["OFF"], "approved": None}.get(word, word)
    assert word in ("OFF", "approved") or word in a["REASONS"], word
    body = approved_head.answer(7, *given)
    assert (body["reason"], body["card"], body["counted"], body["approved_head"]) == (
        reason, card, counted, head,
    )  # fmt: skip
    assert (body["pr"], body["needed"], body["observed"]) == (7, given[0], given[2])
    assert len(body["approvals"]) == listed
    assert card is not None or body["report_head"] is None  # no reported head without a card
    assert type(body["counted"]) is int and type(body["needed"]) is int


def test_the_cli_writes_the_same_words_where_it_works_the_reason_out() -> None:
    """The CLI's `_valid` names the four reasons in its code, not through `REASONS`: the
    words there are the constant's, so the table above stands for both."""
    a = cli_constants("approvedhead")
    _, tree = _cli_source("approvedhead")
    (valid,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_valid"]
    assert set(a["REASONS"]) <= _texts(valid)
    assert {word for _, _, (word, *_) in SITUATIONS} == {"OFF", "approved", *a["REASONS"]}


# --- what the hub's own checks take ---


def looser(good: str) -> list[str]:
    """`good` and what a looser check than the CLI's would take beside it: another case, a
    line break or a blank at an end or inside, a digit or a letter outside ASCII that a
    Unicode class or a case fold would take (`٣`, `３`, `ſ`, the Kelvin sign)."""
    return [
        good, good.upper(), good.capitalize(), good + "\n", good + "\r\n", good + " ",
        " " + good, good[:2] + " " + good[2:], good[:2] + "\n" + good[2:], "٣" + good[1:],
        "３" + good[1:], good[:-1] + "٣", good[:-1] + "ſ", good[:-1] + "K",
    ]  # fmt: skip


def _model(pattern: str) -> Callable[[str], bool]:
    """What a request model of the hub's takes for a text field with `pattern`."""
    adapter: TypeAdapter[str] = TypeAdapter(Annotated[str, Field(pattern=pattern)])

    def takes(value: str) -> bool:
        try:
            adapter.validate_python(value)
        except ValidationError:
            return False
        return True

    return takes


def _report_takes(head: str) -> bool:
    """Whether the hub stores a report with this `head` (`tasks._check_report`)."""
    try:
        tasks._check_report(tasks.ReportIn(**{**_report(), "head": head, "remote_head": head}))
    except (ApiError, ValidationError):
        return False
    return True


def _whole(pattern: re.Pattern[str]) -> Callable[[str], bool]:
    """The hub checks with `fullmatch` wherever it uses this pattern."""
    return lambda value: pattern.fullmatch(value) is not None


def checks() -> list[tuple[str, Callable[[str], bool], re.Pattern[str], list[str]]]:
    a, n = cli_constants("approvedhead"), cli_constants("names")
    return [
        ("a report's head", _report_takes, a["REPORT_HEAD"], looser(SHA)),
        ("a report's head, once", _whole(tasks.SHA), a["REPORT_HEAD"], looser("abcdef1")),
        ("a review's head", _whole(reviews.HEAD), a["HEAD"], looser(SHA)),
        ("a handle of a request model", _model(models.HANDLE_PATTERN),
         re.compile(n["HANDLE_TEXT"]), looser("coder-1")),
        ("a handle outside one", _whole(handles.FORMAT), re.compile(n["HANDLE_TEXT"]),
         looser("coder-1")),
        ("a handle as an owner", _model(models.HANDLE_PATTERN), n["OWNER"], looser("coder-1")),
        ("a slug", _model(models.SLUG_PATTERN), n["SLUG"], looser("maity-2")),
        ("a clone's name", _model(placements.CLONE_PATTERN), n["TOKEN"], looser("agent-3")),
        ("a full name", _whole(namespace.FULL_NAME), n["FULL_NAME"],
         [*looser("oliver/maity"), "oliver/maity/x", "oliver//maity", "oliver/ maity"]),
    ]  # fmt: skip


CHECKS = checks() if HERE else []


@pytest.mark.parametrize(
    ("hub", "cli", "examples"), [row[1:] for row in CHECKS], ids=[row[0] for row in CHECKS]
)
def test_what_the_hubs_check_takes_the_clis_pattern_takes(
    hub: Callable[[str], bool], cli: re.Pattern[str], examples: list[str]
) -> None:
    """The hub's accepted texts are inside the CLI's, over texts made to tell a looser check
    from the CLI's: the first is a good one and both take it; of the rest the hub takes none
    that the CLI refuses."""
    assert hub(examples[0]) and cli.fullmatch(examples[0])
    assert [one for one in examples if hub(one) and not cli.fullmatch(one)] == []


# --- what the hub puts into an answer ---


def test_an_observation_is_given_only_as_the_cli_takes_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """`approved_head.observed` over a stored read in each state the hub knows and with each
    head a looser check would take: `None`, or the CLI's two keys with a state of the CLI's
    list and a head the CLI takes as one; the good head is given in every state."""
    a = cli_constants("approvedhead")
    states = [*approved_head.STATES, "draft", "OPEN", "open\n", None]
    for state in states:
        for head in [*looser(SHA), SHA[:12], "ab" * 32, None]:
            stored = {"found": True, "state": state, "head_sha": head}
            monkeypatch.setattr(cards, "pr_observation", lambda *_, stored=stored: stored)
            seen = approved_head.observed(None, "prj-1", 7)  # type: ignore[arg-type]
            if state in approved_head.STATES and head == SHA:
                assert seen == {"state": state, "head_sha": SHA}
            if seen is not None:
                assert set(seen) == set(a["OBSERVED_KEYS"])
                assert seen["state"] in a["STATES"] and a["HEAD"].fullmatch(seen["head_sha"])
    monkeypatch.setattr(cards, "pr_observation", lambda *_: {"found": False, **SEEN})
    assert approved_head.observed(None, "prj-1", 7) is None  # type: ignore[arg-type]


def test_a_pull_requests_number_is_given_only_in_the_clis_range() -> None:
    """`own_approvals.pr_in_range`, which the read's route asks: an integer from 1 to the
    CLI's `INT_MAX` and no boolean, both bounds reached."""
    a = cli_constants("approvedhead")
    top = a["INT_MAX"]
    for number in (1, 7, top):
        assert own_approvals.pr_in_range(number) == number
    for number in (0, -1, top + 1, 2**63, True, False, "7", 7.0, None):
        assert own_approvals.pr_in_range(number) is None


def test_an_approval_is_shown_with_each_value_under_its_key() -> None:
    """`Approval.shown`: the member under `by`, its kind under `kind`, the head, the seq; an
    id the hub makes for the kind is one the CLI takes for that kind and for no other."""
    a = cli_constants("approvedhead")
    for kind, pattern in a["KINDS"].items():
        for member in made(kind):
            shown = Approval(member, kind, SHA, 5).shown()
            assert shown == {"by": member, "kind": kind, "head": SHA, "seq": 5}
            assert pattern.fullmatch(shown["by"]) and a["HEAD"].fullmatch(shown["head"])
            others = [p for k, p in a["KINDS"].items() if k != kind]
            assert not any(other.fullmatch(member) for other in others)


def test_card_ids_found_in_a_text_are_lowered_ids_the_cli_takes() -> None:
    """The hub's pattern takes any case because `forge.card_ids` lowers what it finds: an id
    written in capitals in a pull request comes out as the id the CLI's pattern takes."""
    a = cli_constants("approvedhead")
    found = forge.card_ids("Closes TSK-3F9K2M7Q1X8Z, see Rel-0a and CTR-ZZ9 (tsk-3f9k2m7q1x8z).")
    assert found == ["tsk-3f9k2m7q1x8z", "rel-0a", "ctr-zz9"]
    assert all(a["CARD"].fullmatch(one) for one in found)


def test_the_reads_own_answer_is_one_the_cli_takes_place_by_place(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """The read itself, on a project that asks for two approvals, with a card the hub made,
    its report, a stored read of the pull request and an agent's and a human's approval:
    every place of the answer against the CLI's constants. Here the pairing shows that no
    constant of the hub's holds: an agent's id comes with `agent`, a human's with `human`."""
    a = cli_constants("approvedhead")
    owner = flow.human(make_client, migrated)
    flow.project(owner)
    team = Team(owner, make_client)
    _review(team.first, team.card)
    _review(team.owner, team.card)
    _observe(migrated)
    body = _read(team.owner)
    assert set(body) == set(a["ANSWER_KEYS"])
    assert (body["pr"], body["needed"], body["counted"], body["reason"]) == (7, 2, 2, None)
    assert body["card"] == team.card and a["CARD"].fullmatch(body["card"])
    assert body["report_head"] is None or a["REPORT_HEAD"].fullmatch(body["report_head"])
    assert set(body["observed"]) == set(a["OBSERVED_KEYS"])
    assert body["observed"]["state"] in a["STATES"]
    assert a["HEAD"].fullmatch(body["observed"]["head_sha"])
    assert body["approved_head"] == body["observed"]["head_sha"]
    assert a["HEAD"].fullmatch(body["approved_head"])
    entries = body["approvals"]
    assert [(e["by"], e["kind"]) for e in entries] == [
        (team.first.id, "agent"), (team.owner.id, "human"),
    ]  # fmt: skip
    assert {e["kind"] for e in entries} == set(a["KINDS"])
    last = 0
    for entry in entries:
        assert set(entry) == set(a["APPROVAL_KEYS"])
        assert a["KINDS"][entry["kind"]].fullmatch(entry["by"])
        assert a["HEAD"].fullmatch(entry["head"])
        assert type(entry["seq"]) is int and last < entry["seq"] <= a["SEQ_MAX"]  # oldest first
        last = entry["seq"]


def test_the_tables_read_both_modules_and_hold_both_relations() -> None:
    """The reader found the constants (a rename in the CLI fails in `rows`, with the name),
    and both relations are in the table."""
    a, n = cli_constants("approvedhead"), cli_constants("names")
    assert {"CARD", "KINDS", "HEAD", "REPORT_HEAD", "STATES", "REASONS", "ANSWER_KEYS"} <= set(a)
    assert {"HANDLE_TEXT", "OWNER", "SLUG", "TOKEN", "FULL_NAME", "GLOBAL_NAME"} <= set(n)
    assert {row[0] for row in ROWS if row[1] == EQUAL} and {row[1] for row in ROWS} == {
        EQUAL,
        TAKES,
    }
    assert len({row[0] for row in ROWS}) == len(ROWS)
    assert len({row[0] for row in CHECKS}) == len(CHECKS)
