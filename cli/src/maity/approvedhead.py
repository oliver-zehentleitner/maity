"""Which head a merge command merges (docs/api.md §13, the seven cases of `maity gh pr merge`;
§6.1 `policy.head_approvals`; §11.7, the approved-head read).

One decision for every forge's merge command: the hub says whether the project asks for an
approved head, and when it does, which head that is. The command then merges exactly the head
this module names, pinned with the forge's own head guard, or nothing. Nothing here knows a
forge: what comes in is the pull request's number, the head the caller named (or none) and a
function that reads the hub; what goes out is a `Decision`.

The project's setting comes from the key `head_approvals` of `policy` in the project read
(`GET /projects/{owner}/{slug}`), never from a refusal of any read: only a `200` whose
`policy` object lacks the key is a hub that predates the rule (case 1), and only the JSON
integer `0`, or the approved-head read's own `200` with `reason: off`, is a project that asks
for none (case 2). Every other answer refuses (cases 4 to 7).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from maity import hub

HEAD = re.compile(r"[0-9a-f]{40}")  # a head is a full commit id, compared whole (§2.3)
# A card's id as the hub names it. The CLI prints it and never parses it (§1.1), so the shape
# is a bounded token; a `card` of any other shape is no answer of §11.7.
CARD = re.compile(r"[a-z]{2,8}-[0-9a-z][0-9a-z-]{0,63}", re.ASCII)
# The reasons of §11.7 that leave a pull request without an approved head while the project
# asks for one, in the hub's order. `off` is not among them: it crosses to case 2.
REASONS = ("no_card", "several_cards", "not_observed", "not_approved")
OFF = "off"
# The keys of §11.7's answer, which the hub sends every time, whatever the case. An answer
# that lacks one is no answer of §11.7 (case 5); one with more keys is taken, so that the hub
# can add one. The same for `observed` where it is an object.
ANSWER_KEYS = (
    "pr", "card", "report_head", "observed", "needed", "counted", "approved_head", "approvals",
    "reason",
)  # fmt: skip
OBSERVED_KEYS = ("state", "head_sha")

# How one read of the hub ended (`Answer.kind`).
ANSWERED = "answered"  # an HTTP success with a body the client decoded; `status`, `body`
REFUSED = "refused"  # an HTTP error; `code` is the hub's code, or `HTTP <status>` without one
UNREADABLE = "unreadable"  # an answer came, but none the client could read as JSON
UNREACHED = "unreached"  # no answer came through; `detail` says what the client saw


@dataclass(frozen=True)
class Answer:
    """One read of the hub, as `decide` takes it."""

    kind: str
    status: int | None = None
    body: Any = None
    code: str | None = None
    detail: str = ""


# Reads the project (no parts) or something below it (`"pulls", "<number>", "approved-head"`).
Read = Callable[..., Answer]


class NotMerged(Exception):
    """The decision merges nothing; the text is the line the command prints."""


@dataclass(frozen=True)
class Decision:
    """What the merge command does: `head` is the one head it merges, pinned, or None when it
    merges nothing; then `reason` is a fixed word for why and `message` the line it prints.
    `case` is the case of §13 (0: refused before any read). `approved` says the head is the
    hub's approved head (case 3) and not the caller's own (cases 1 and 2); `card` is the card
    the read named, where it named one."""

    case: int
    head: str | None = None
    approved: bool = False
    card: str | None = None
    reason: str | None = None
    message: str | None = None

    def pinned(self) -> str:
        """The head to merge; NotMerged, with the line to print, when there is none."""
        if self.head is None:
            raise NotMerged(self.message or "not merged")
        return self.head


def reads(call: Callable[..., Any], path: Callable[..., str]) -> Read:
    """A `Read` over a signing client: `call` is its `call` (`hub.Client.call`), `path` gives
    the path of the project or of something below it (`Session.project_path`). Each read is
    one `GET`, taken with its status, and every way it can fail becomes an `Answer`: none of
    them is an exception here, so that `decide` rules on each."""

    def read(*parts: str) -> Answer:
        try:
            got = call("GET", path(*parts), with_status=True)
        except hub.HubError as exc:
            if exc.unreached:
                return Answer(UNREACHED, detail=str(exc))
            if exc.status is None:
                return Answer(UNREADABLE)
            coded = isinstance(exc.code, str) and hub.ERROR_CODE.fullmatch(exc.code)
            code = exc.code if coded else f"HTTP {exc.status}"
            return Answer(REFUSED, status=exc.status, code=code)
        # A status and a body, as `with_status` gives them; anything else is no answer read.
        if not (isinstance(got, tuple) and len(got) == 2 and type(got[0]) is int):
            return Answer(UNREADABLE)
        return Answer(ANSWERED, status=got[0], body=got[1])

    return read


def _no(case: int, reason: str, text: str, card: str | None = None) -> Decision:
    return Decision(case, reason=reason, message=f"not merged: {text}", card=card)


def _count(value: object, least: int) -> bool:
    """A JSON integer from `least` up. A boolean is none: JSON's `true` is no number, though
    Python reads it as `1`."""
    return type(value) is int and value >= least


def _setting(project: Answer) -> tuple[int | None, str | None]:
    """The project's `head_approvals` from the project read, and what was wrong with the read
    when it does not say: `(None, None)` for a hub that predates the rule (a `200` whose
    `policy` object has no such key), `(n, None)` for the JSON integer `n` from 0 up, and
    `(None, what)` for everything else (§13, case 6)."""
    if project.kind == REFUSED:
        return None, project.code or "an error"
    if project.kind != ANSWERED:
        return None, "no JSON"
    if project.status != 200:
        return None, f"HTTP {project.status}"
    if not isinstance(project.body, dict):
        return None, "the body is no JSON object"
    if "policy" not in project.body:
        return None, "no policy"
    policy = project.body["policy"]
    if policy is None:
        return None, "policy is null"
    if not isinstance(policy, dict):
        return None, "policy is no JSON object"
    if "head_approvals" not in policy:
        return None, None
    needed = policy["head_approvals"]
    if not _count(needed, 0):
        return None, "head_approvals is no integer from 0 up"
    return needed, None


def _own_head(case: int, pr: str, given: str | None, why: str) -> Decision:
    """Cases 1 and 2: the head merged is the one the caller named, which is required."""
    if given is None:
        return _no(
            case,
            "head_required",
            f"{pr}: {why}, so name the head to merge with --match-head-commit <sha>",
        )
    return Decision(case, head=given)


def decide(read: Read, number: int, given: str | None, shown: str | None = None) -> Decision:
    """The decision for pull request `number`, whose caller named the head `given` (None:
    none). `shown` is how the forge writes the pull request (`#<number>` when left out).

    The project is read first. Without the key, or with `0`, the caller's own head is merged
    and the approved-head read is not made. Above `0` the approved-head read is made, and only
    its `approved_head` is merged: a `given` that differs from it refuses, naming both. The
    head in a Decision that merges is always a full commit id; nothing else is ever returned
    as one.

    `number` is an integer from 1 up and never a boolean: anything else is the caller's
    mistake, a ValueError before any read, not a case of §13 (a command checks what its user
    typed before it calls). A `given` that is not None and no full commit id refuses."""
    if type(number) is not int or number < 1:
        raise ValueError(f"a pull request's number is an integer from 1 up, not {number!r}")
    pr = shown or f"#{number}"
    if given is not None and not (isinstance(given, str) and HEAD.fullmatch(given)):
        return _no(0, "head_format", f"{pr}: the head named is no full commit id")
    project = read()
    if project.kind == UNREACHED:
        return _no(7, "hub_unreached", f"the hub did not answer for the project: {project.detail}")
    needed, wrong = _setting(project)
    if wrong is not None:
        return _no(
            6,
            "project_unclear",
            "the hub's answer for the project does not say whether it asks for an approved "
            f"head ({wrong})",
        )
    if needed is None:
        return _own_head(1, pr, given, "this hub knows no approved head")
    if needed == 0:
        return _own_head(2, pr, given, "the project asks for no approved head")
    answer = read("pulls", str(number), "approved-head")
    if answer.kind == UNREACHED:
        return _no(
            7,
            "hub_unreached",
            f"the hub did not answer for the approved head of {pr}: {answer.detail}",
        )
    return _approved(answer, number, pr, given)


def _approved(answer: Answer, number: int, pr: str, given: str | None) -> Decision:
    """Cases 3, 4 and 5, and `off`, from the approved-head read of a project that asks for
    one. An answer is taken only in the shape §11.7 gives it for its case; any other, an
    answer for another number included, is case 5."""

    def refused(code: str) -> Decision:
        return _no(
            5,
            "read_refused",
            f"the project asks for an approved head and the hub gave none for {pr} ({code})",
        )

    if answer.kind == REFUSED:
        return refused(answer.code or "an error")
    if answer.kind != ANSWERED:
        return refused("no JSON")
    if answer.status != 200:
        return refused(f"HTTP {answer.status}")
    body = answer.body
    # Every key of the answer has to be there before any of them is read: a key left out is
    # never taken for `null`, `0` or an empty list. Keys the hub adds later are let through.
    if not isinstance(body, dict) or any(key not in body for key in ANSWER_KEYS):
        return refused("an answer of another shape")
    observed = body["observed"]
    if observed is not None and not (
        isinstance(observed, dict) and all(key in observed for key in OBSERVED_KEYS)
    ):
        return refused("an answer of another shape")
    if not isinstance(body["approvals"], list):
        return refused("an answer of another shape")
    if type(body["pr"]) is not int or body["pr"] != number:
        return refused("an answer for another pull request")
    head, reason, needed, counted, named = (
        body["approved_head"],
        body["reason"],
        body["needed"],
        body["counted"],
        body["card"],
    )
    card = named if isinstance(named, str) and CARD.fullmatch(named) else None
    seen = observed["head_sha"] if observed is not None else None
    if not (isinstance(seen, str) and HEAD.fullmatch(seen)):
        seen = None  # no head the hub has observed
    if head is not None:
        approved = (
            isinstance(head, str)
            and HEAD.fullmatch(head) is not None
            and reason is None
            and card is not None
            and seen is not None  # no head is approved on what the hub has not seen (§11.7)
            and type(needed) is int  # never a boolean, as `_count`
            and needed >= 1
            and _count(counted, needed)
        )
        if not approved:
            return refused("an answer of another shape")
        if given is not None and given != head:
            return _no(
                3,
                "head_differs",
                f"{pr} ({card}): the head named, {given}, is not the approved head {head}",
                card,
            )
        return Decision(3, head=head, approved=True, card=card)
    if reason == OFF and type(needed) is int and needed == 0:
        # The policy went to 0 between the two reads, which a human with `project:admin`
        # does: taken from the hub's own `200` alone, and then as case 2.
        return _own_head(2, pr, given, "the project asks for no approved head")
    none = f"{pr} has no approved head"
    if reason == "no_card" and named is None:
        return _no(4, reason, f"{none} (no_card: no card's report names this pull request)")
    if reason == "several_cards" and named is None:
        return _no(
            4,
            reason,
            f"{none} (several_cards: more than one card's report names this pull request)",
        )
    none = f"{pr} ({card}) has no approved head"
    if reason == "not_observed" and card is not None and observed is None:
        return _no(
            4, reason, f"{none} (not_observed: the hub holds no read of this pull request)", card
        )
    if reason == "not_approved" and card is not None:
        counts = _count(needed, 1) and _count(counted, 0)
        if seen is not None and counts:
            return _no(
                4,
                reason,
                f"{none} (not_approved: {counted} of {needed} approvals on {seen})",
                card,
            )
    return refused("an answer of another shape")
