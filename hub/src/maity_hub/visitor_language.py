"""The visitor's language (docs/api.md §16.7): the languages of a setting in their fixed order,
and the one of them a visitor is served, from `?lang=` and the parts of `Accept-Language` the hub
reads. The rendered pages (`render`, `frame`) choose by it, and so do the pages and mails that
are not rendered there (`registration_mail`, `auth_pages`, `routes/email_sign_in.py`,
`routes/register_page.py`). `languages` is the list of the languages themselves.
"""

from __future__ import annotations

from collections.abc import Iterable


def ordered_languages(pages: Iterable[str], default: str) -> list[str]:
    """The languages of a setting in one fixed order, the default first and the rest
    alphabetically: never the order a database keeps the keys in (PostgreSQL's jsonb sorts them,
    MySQL's JSON does too), so the language bar, `hreflang`, the fallback page and the choice of
    a language when nothing matches are the same on every database (§16.7)."""
    return sorted(pages, key=lambda tag: (tag != default, tag))


def offered_match(tag: str, offered: list[str]) -> str | None:
    """The offered language a lowercase `Accept-Language` tag asks for: itself, or one with its
    primary subtag (`zh-CN` reads `zh-Hans`). Traditional Chinese is not served Simplified: such a
    reader goes on to the next language asked for."""
    if tag.startswith(("zh-hant", "zh-tw", "zh-hk", "zh-mo")):
        return None
    primary = tag.split("-")[0]
    for one in offered:
        if one.lower() == tag or one.lower().split("-")[0] == primary:
            return one
    return None


def choose_language(
    offered: list[str], default: str, query: str | None, accept_language: str | None
) -> str:
    """`?lang=` if offered, else the best match of `Accept-Language` among the offered
    languages, else the default language; the default itself only when it is offered."""
    best = best_language(offered, query, accept_language)
    if best is not None:
        return best
    return default if default in offered else (offered[0] if offered else default)


# `Accept-Language` is read only this far: the parts wholly within its first characters, at most
# so many, each tag at most the 35 characters BCP 47 asks every implementation to support. The
# work per request then depends on these limits, not on the header's size (§16.7): nothing past
# them is copied, split or converted.
ACCEPT_CHARS = 1024
ACCEPT_PARTS = 20
TAG_MAX = 35


def accept_parts(accept_language: str | None) -> list[str]:
    """The parts of an `Accept-Language` the hub reads: those wholly within its first
    `ACCEPT_CHARS` characters, at most `ACCEPT_PARTS`. A part the limit cuts is not read."""
    header = accept_language or ""
    if len(header) <= ACCEPT_CHARS:
        return header.split(",", ACCEPT_PARTS)[:ACCEPT_PARTS]
    # One character more: a comma there means the last part read ends at the limit.
    return header[: ACCEPT_CHARS + 1].split(",")[:-1][:ACCEPT_PARTS]


def best_language(offered: list[str], query: str | None, accept_language: str | None) -> str | None:
    """`?lang=` if offered, else the best match among the parts of `Accept-Language` the hub
    reads (`accept_parts`), else nothing."""
    if query in offered:
        return str(query)
    ranked: list[tuple[float, int, str]] = []
    for position, part in enumerate(accept_parts(accept_language)):
        tag, _, rest = part.strip().partition(";")
        if len(tag.strip()) > TAG_MAX:
            continue
        weight = 1.0
        if rest.strip().startswith("q="):
            try:
                weight = float(rest.strip()[2:])
            except ValueError:
                weight = 0.0
        match = offered_match(tag.strip().lower(), offered)
        if match is not None and weight > 0:
            ranked.append((-weight, position, match))
    return sorted(ranked)[0][2] if ranked else None
