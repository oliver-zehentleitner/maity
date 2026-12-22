"""`runner_revoke.effective_revoked_at`: since when a credential counts as revoked (§15.3).

The one rule the credential counts and the credential view read
(`member_views._credential_counts`, `member_views._revocation`) and `runner_revoke.due` asks: a
written revocation, else a `revoke_due_at` that is now or earlier.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from maity_hub import clock, runner_revoke

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
BEFORE = NOW - timedelta(minutes=5)
AFTER = NOW + timedelta(minutes=5)


def row(revoked_at: datetime | None, revoke_due_at: datetime | None) -> Any:
    return SimpleNamespace(revoked_at=revoked_at, revoke_due_at=revoke_due_at)


@pytest.mark.parametrize(
    ("revoked_at", "revoke_due_at", "expected", "is_due"),
    [
        pytest.param(BEFORE, None, BEFORE, False, id="written"),
        pytest.param(AFTER, BEFORE, AFTER, False, id="written-wins-over-a-passed-due"),
        pytest.param(BEFORE, AFTER, BEFORE, False, id="written-wins-over-a-coming-due"),
        pytest.param(None, BEFORE, BEFORE, True, id="due-in-the-past"),
        pytest.param(None, NOW, NOW, True, id="due-exactly-now"),
        pytest.param(None, NOW + timedelta(microseconds=1), None, False, id="due-just-after-now"),
        pytest.param(None, AFTER, None, False, id="due-in-the-future"),
        pytest.param(None, None, None, False, id="neither"),
    ],
)
def test_since_when_a_credential_counts_as_revoked(
    revoked_at: datetime | None,
    revoke_due_at: datetime | None,
    expected: datetime | None,
    is_due: bool,
) -> None:
    found = row(revoked_at, revoke_due_at)
    assert runner_revoke.effective_revoked_at(found, NOW) == expected
    # `due` is the same rule at the hub's clock: only a passed due date nobody wrote yet.
    clock.set_source(lambda: NOW)
    try:
        assert runner_revoke.due(found) is is_due
    finally:
        clock.reset()


def test_a_runner_credentials_row_has_no_due_date() -> None:
    """Its row has no `revoke_due_at` column (`auth/caller.py` asks `due` of it too)."""
    live = SimpleNamespace(revoked_at=None)
    written = SimpleNamespace(revoked_at=BEFORE)
    assert runner_revoke.effective_revoked_at(live, NOW) is None
    assert runner_revoke.effective_revoked_at(written, NOW) == BEFORE
    clock.set_source(lambda: NOW)
    try:  # never due: nothing falls due without the column
        assert runner_revoke.due(live) is False
        assert runner_revoke.due(written) is False
    finally:
        clock.reset()
