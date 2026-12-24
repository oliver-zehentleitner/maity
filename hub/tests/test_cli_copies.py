"""The CLI's copies of the hub's ids, listed values and name rules, held to the hub's own
definitions from the hub's side (hub/context/testing.md, the entry on the CLI's copies).

`cli/src/maity/approvedhead.py` and `cli/src/maity/names.py` each write down what the hub
defines: the CLI is another package and imports nothing of the hub. The CLI's tests compare
the two by reading the hub's source (`cli/tests/test_approvedhead.py`,
`cli/tests/test_names.py`), and CI runs them only for a change under `cli/`. This file is the
same comparison where a change under `hub/` runs it: the hub's side is the imported object,
the CLI's side is read from its source, since the CLI is not installed where the hub's tests
run.

One table, `ROWS`: what is compared, the relation, the hub's side, the CLI's side.

- `EQUAL`: the two are the same value.
- `TAKES`: the CLI's pattern is the wider one on purpose, and takes every example of the
  hub's side as a whole string. The examples are made by the hub (`ids.new_id`, each prefix
  with each character of the alphabet) or stand at the bounds of a pattern of the hub's; such
  a pattern is given with them and must take them too, and an `EQUAL` row pins its text, so a
  bound the hub moves fails here and is then looked at against the CLI's.
"""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path
from typing import Any

import pytest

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
from maity_hub.routes import placements, tasks

CLI = Path(__file__).resolve().parents[2] / "cli"
# Only a tree without `cli/` at all skips (the tests copied out of the repository): in a
# checkout a file of the CLI's that moved fails the collection instead.
HERE = CLI.is_dir()
pytestmark = pytest.mark.skipif(not HERE, reason="no cli/ beside hub/: not the repository")

EQUAL, TAKES = "equal", "the cli takes all of the hub's"


def cli_constants(module: str) -> dict[str, Any]:
    """The constants of `cli/src/maity/<module>.py`: every module-level `NAME = <expression>`
    with a name in capitals, the expression evaluated with `re` and the constants above it
    and nothing else. Nothing of the CLI is imported, and no statement of it runs."""
    path = CLI / "src" / "maity" / f"{module}.py"
    found: dict[str, Any] = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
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
    `kind`. No constant either."""
    tree = ast.parse(inspect.getsource(own_approvals.latest_approves))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "kind" for target in node.targets
        ):
            found |= _texts(node.value)
    return found


def made(entities: set[str]) -> list[str]:
    """Ids as the hub makes them for `entities`: `new_id` and `derived_id`, and each prefix
    with each character of the hub's alphabet at the hub's length."""
    found: list[str] = []
    for entity in sorted(entities):
        found += [ids.new_id(entity) for _ in range(20)]
        found.append(ids.derived_id(entity, b"seed"))
        found += [f"{ids.PREFIXES[entity]}-{c * ids.RANDOM_LENGTH}" for c in ids.CROCKFORD]
    return found


SHA, OLD = "4a59187965ed2fca8c6ecb874d053823ba14ce91", "0" * 40
SEEN = {"state": "open", "head_sha": SHA}
TWO = [Approval("agt-a", "agent", SHA, 5), Approval("hum-b", "human", SHA, 9)]
ONE_CARD, TWO_CARDS = [("tsk-1", SHA)], [("tsk-1", SHA), ("tsk-2", OLD)]
# One answer of `approved_head.answer` per way it ends, by the reason it gives.
ANSWERS: dict[str | None, dict[str, Any]] = {
    body["reason"]: body
    for body in (
        approved_head.answer(7, 0, ONE_CARD, SEEN, []),
        approved_head.answer(7, 2, [], SEEN, []),
        approved_head.answer(7, 2, TWO_CARDS, SEEN, TWO),
        approved_head.answer(7, 2, ONE_CARD, None, TWO),
        approved_head.answer(7, 2, ONE_CARD, SEEN, TWO[:1]),
        approved_head.answer(7, 2, ONE_CARD, SEEN, TWO),
    )
}


def answer_reasons() -> set[str | None]:
    """Every `reason` the source of `approved_head.answer` writes, `None` among them: a
    reason the six answers above do not reach is still found."""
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


def rows() -> list[tuple[str, str, Any, Any]]:
    a, n = cli_constants("approvedhead"), cli_constants("names")
    handle, slug = n["HANDLE_TEXT"], n["SLUG_TEXT"]
    of_cards, kinds = card_entities(), member_kinds()
    return [
        # --- cli/src/maity/approvedhead.py ---
        ("the card prefixes", EQUAL, {ids.PREFIXES[e] for e in of_cards}, set(a["CARD_PREFIXES"])),
        ("no card prefix twice", EQUAL, len(of_cards), len(a["CARD_PREFIXES"])),
        # The hub's one pattern for a card id is the CLI's between the hub's two look-arounds.
        # The hub finds an id in a text in any case and lowers it (`forge.card_ids`); the
        # CLI's is the lowered id alone, so the flags are not compared.
        ("the card id's pattern", EQUAL, forge._CARD_ID.pattern, a["CARD"].pattern.join(AROUND)),
        ("every card id the hub makes", TAKES, (forge._CARD_ID, made(of_cards)), a["CARD"]),
        ("the kinds of a member that approves", EQUAL, kinds, set(a["KINDS"])),
        *(
            (f"every id the hub makes for a member of kind {kind}", TAKES, (None, made({kind})),
             a["KINDS"][kind])
            for kind in sorted(kinds)
        ),
        ("a head (a review's)", EQUAL, (reviews.HEAD.pattern, reviews.HEAD.flags),
         (a["HEAD"].pattern, a["HEAD"].flags)),
        ("a head (a report's, compared whole)", EQUAL, tasks.FULL_SHA.pattern, a["HEAD"].pattern),
        # What a report may carry as its head is pinned as written; the CLI's `report_head`
        # takes all of it. What the read then sends of it is the hub's to narrow.
        ("a report's head, as the hub takes one", EQUAL, tasks.SHA.pattern, HEX + "{7,64}"),
        ("every head a report may carry", TAKES,
         (tasks.SHA, ["0" * 7, "abcdef1", SHA, "f" * 40, "ab" * 32, "9" * 64]), a["REPORT_HEAD"]),
        ("the states of an observation", EQUAL, approved_head.STATES, a["STATES"]),
        ("a pull request's largest number", EQUAL, own_approvals.REVIEW_PR_MAX, a["INT_MAX"]),
        ("the largest head_approvals", EQUAL, policy.HEAD_APPROVALS_MAX, a["INT_MAX"]),
        ("the reasons, with off", EQUAL, set(ANSWERS) - {None}, {a["OFF"], *a["REASONS"]}),
        ("no reason the answers above miss", EQUAL, answer_reasons(), set(ANSWERS)),
        *(
            (f"the answer's keys ({reason})", EQUAL, set(body), set(a["ANSWER_KEYS"]))
            for reason, body in ANSWERS.items()
        ),
        ("the keys of an approval", EQUAL, set(TWO[0].shown()), set(a["APPROVAL_KEYS"])),
        # --- cli/src/maity/names.py ---
        ("a handle", EQUAL, models.HANDLE_PATTERN, f"^{handle}$"),
        ("a handle outside a request model", EQUAL, handles.FORMAT.pattern, f"^{handle}$"),
        ("a slug", EQUAL, models.SLUG_PATTERN, n["SLUG"].pattern),
        ("a project's full name as resolved", EQUAL, namespace.FULL_NAME.pattern,
         rf"\A({handle})/({slug})\Z"),
        ("a clone's name", EQUAL, placements.CLONE_PATTERN, n["TOKEN"].pattern),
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


def test_the_keys_of_an_observation_are_the_clis(monkeypatch: pytest.MonkeyPatch) -> None:
    """`approved_head.observed` over a stored read in each state the hub knows: the two keys
    the CLI asks for, a state of the CLI's list and a head the CLI takes as one."""
    a = cli_constants("approvedhead")
    for state in approved_head.STATES:
        stored = {"found": True, "state": state, "head_sha": SHA}
        monkeypatch.setattr(cards, "pr_observation", lambda *_, stored=stored: stored)
        seen = approved_head.observed(None, "prj-1", 7)  # type: ignore[arg-type]
        assert seen is not None and set(seen) == set(a["OBSERVED_KEYS"])
        assert seen["state"] in a["STATES"] and a["HEAD"].fullmatch(seen["head_sha"])


def test_the_table_reads_both_modules_and_every_copy_the_cli_s_tests_hold() -> None:
    """The reader found the constants (a rename in the CLI fails in `rows`, with the name),
    and both relations are in the table for both modules."""
    a, n = cli_constants("approvedhead"), cli_constants("names")
    assert {"CARD", "KINDS", "HEAD", "REPORT_HEAD", "STATES", "REASONS", "ANSWER_KEYS"} <= set(a)
    assert {"HANDLE_TEXT", "OWNER", "SLUG", "TOKEN", "FULL_NAME", "GLOBAL_NAME"} <= set(n)
    assert {row[1] for row in ROWS} == {EQUAL, TAKES}
    assert len({row[0] for row in ROWS}) == len(ROWS)
