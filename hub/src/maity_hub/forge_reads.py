"""A route's read of its project's own repository (§11.4): the project's reader, refused when
it does not read the repository, and the answers to a read the forge refuses or does not
give. One copy for the contract reads and the issue import; the probe and the Keep the Why
views answer with details of their own and keep their own code."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import Request

from maity_hub import errors, forge
from maity_hub.access import Membership
from maity_hub.deps import reader_of


def require_configured(
    caller: Any, mine: Membership, fg: forge.Forge, *, github_only: bool = False
) -> None:
    """`forge_refusal` for this reader when `fg` does not read the project's repository, with
    the reason `forge.unread_reason` gives."""
    url = mine.project.repository_url
    if not fg.configured_for(url):
        reason = forge.unread_reason(fg, url, github_only=github_only)
        raise errors.forge_refusal_for(caller, mine, reason)


def reader(
    request: Request,
    caller: Any,
    mine: Membership,
    *,
    github_only: bool = False,
    spend: Callable[[], None] | None = None,
) -> forge.Forge:
    """The project's reader (`Forge.for_project`, `spend` as it takes it), refused as
    `require_configured` says."""
    fg = reader_of(request).for_project(mine.project.id, spend=spend)
    require_configured(caller, mine, fg, github_only=github_only)
    return fg


@contextmanager
def answering(caller: Any, mine: Membership) -> Iterator[None]:
    """A forge read in the block, answered for this reader: `NotCoveredError` as its
    `forge_refusal`, `ForgeUnavailableError` as `probe_unavailable` with its `retry_at`."""
    try:
        yield
    except forge.NotCoveredError as error:
        raise errors.forge_refusal_for(caller, mine, error.reason) from None
    except forge.ForgeUnavailableError as error:
        raise errors.probe_unavailable(error.retry_at) from None
