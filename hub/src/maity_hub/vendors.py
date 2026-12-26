"""The list from model to vendor, and the stamp on a review result (docs/api.md §6.36, "The
vendor").

A review result is stamped once, when it is written, with the vendor of the model that reviewed:
the model the sending instance's session reports, else the one the reviewer declares in
`review.model`, and the session's harness where no model was read or the list places none. A
result a bridge sends (`Maity-For`, §2.3) comes from no session of the served agent, so only its
declared model is read. A human's result is stamped `human`. The stamp is never recomputed: a
later resume, a change of the list or of a membership moves no verdict to another vendor.

The list is the hub's, as the lead's ruling A on the build plan wrote it (2026-12-25): `anthropic`,
`openai`, `google`, `xai` and `other`, or `None` where neither the model nor the harness is one it
can place. A model and a harness are compared without regard to case; a harness as
`hints.wait_timeout` compares one (`harness_key`).
"""

from __future__ import annotations

import re
from typing import Any

MODEL_MAX = 64  # `review.model`, 1–64 characters (§6.36)
REQUIRED_MESSAGE = "this session reports no model: name the model that reviewed in review.model"

ANTHROPIC, OPENAI, GOOGLE, XAI, OTHER, HUMAN = (
    "anthropic",
    "openai",
    "google",
    "xai",
    "other",
    "human",
)
# The makers `<provider>/<model>` names by its provider (§6.36, the model table's last row).
PROVIDERS = (ANTHROPIC, OPENAI, GOOGLE, XAI)
# Claude Code's own names for its models.
_ANTHROPIC_NAMES = ("opus", "sonnet", "haiku")
_PREFIXES = (
    ("claude-", ANTHROPIC),
    ("gpt-", OPENAI),
    ("gemini-", GOOGLE),
    ("grok-", XAI),
    ("kimi-", OTHER),
)
# Another OpenAI model id, as the `o` series: one letter and digits, optionally `-…` (`o3`,
# `o4-mini`); the lead's ruling on the build plan of part 2 (2026-12-25).
_OPENAI_ID = re.compile(r"[a-z][0-9]+(-.*)?", re.S)

# The harness table, by `harness_key`. Every harness not named here, the ones that run any
# maker's model (`opencode`, `pi`, `hermes`, `cline`, `omp`) and `stub` among them, places none.
HARNESSES = {
    "claude code": ANTHROPIC,
    "claude": ANTHROPIC,
    "codex": OPENAI,
    "antigravity": GOOGLE,
    "gemini": GOOGLE,
    "kimi": OTHER,
}


def harness_key(harness: str | None) -> str:
    """A harness as agents write it ("Claude Code", "claude-code", "Oh-My-Pi") in one form:
    case, hyphens, underscores and spacing do not matter (§5.2 `hints.wait_timeout`)."""
    return " ".join((harness or "").lower().replace("-", " ").replace("_", " ").split())


def _plain_model(name: str) -> str | None:
    if name in _ANTHROPIC_NAMES:
        return ANTHROPIC
    for prefix, vendor in _PREFIXES:
        if name.startswith(prefix):
            return vendor
    if _OPENAI_ID.fullmatch(name):
        return OPENAI
    return None


def of_model(model: str | None) -> str | None:
    """The vendor the list places `model` with, or None. `<provider>/<model>` is that provider
    where it is one of the four makers, else the part after the last `/`, read as a model."""
    name = (model or "").strip().lower()
    if not name:
        return None
    if "/" in name:
        provider = name.split("/", 1)[0]
        if provider in PROVIDERS:
            return provider
        return _plain_model(name.rsplit("/", 1)[1])
    return _plain_model(name)


def of_harness(harness: str | None) -> str | None:
    """The vendor the list places `harness` with, or None."""
    return HARNESSES.get(harness_key(harness))


def place(
    model: str | None, harness: str | None, *, read_harness: bool = True
) -> tuple[str | None, bool]:
    """The vendor of a model read, failing that of the harness, and whether it came from the
    harness. `read_harness` False: a bridged result, which has no harness to fall back on."""
    vendor = of_model(model)
    if vendor is not None or not read_harness:
        return vendor, False
    vendor = of_harness(harness)
    return vendor, vendor is not None


def _reported(value: str | None) -> str | None:
    """A session's model or harness as it counts here: one that is empty or blank is none."""
    return value if isinstance(value, str) and value.strip() else None


def session_model(caller: Any) -> str | None:
    """The model the caller's own session reports, for the stamp: never a bridge's, whose
    session is not the served agent's (§6.36, "A result sent through a bridge")."""
    if getattr(caller, "bridge", None) is not None:
        return None
    return _reported(getattr(caller, "model", None))


def declared_model(review: dict[str, Any]) -> str | None:
    """`review.model` as it counts for the stamp and for `required`: a blank one is none
    (§6.36, "The vendor"), though `review` still carries it as given."""
    return _reported(review.get("model"))


def stamp(caller: Any, declared: str | None, kind: str) -> dict[str, Any]:
    """`review_stamp` for a review result `caller` writes now: `{vendor, kind, model_source,
    from_harness}` (§6.36). `declared` is `review.model` as sent, `kind` the sender's standing
    (`own`, `outside` or `human`). The checks that refuse a result (`not_allowed`, `required`)
    are the route's, before this."""
    if kind == HUMAN:
        return {"vendor": HUMAN, "kind": HUMAN, "model_source": None, "from_harness": False}
    bridged = getattr(caller, "bridge", None) is not None
    harness = None if bridged else _reported(getattr(caller, "harness", None))
    own = session_model(caller)
    named = _reported(declared)  # a blank declaration is none
    model: str | None
    source: str | None
    if own is not None:
        model, source = own, "session"
    elif named is not None:
        model, source = named, "declared"
    else:
        model, source = None, None
    vendor, from_harness = place(model, harness, read_harness=not bridged)
    return {"vendor": vendor, "kind": kind, "model_source": source, "from_harness": from_harness}


def of_session(model: str | None, harness: str | None) -> str | None:
    """The vendor of a session's model, failing that of its harness: the author's vendor kept
    with a report (§6.36, "What counts")."""
    return place(_reported(model), _reported(harness))[0]
