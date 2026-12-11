"""docs/api.md §1.3, §6.1: the one builder of `project_closed`, and the check that raises it."""

from __future__ import annotations

import pytest

from maity_hub import errors
from maity_hub.policy import CLOSED_STATES, STATES


def test_project_closed_is_the_409_with_the_state_in_the_message() -> None:
    error = errors.project_closed("archived")
    assert type(error) is errors.ApiError
    assert (error.status, error.code, error.message) == (
        409,
        "project_closed",
        "the project is archived",
    )
    assert error.details == {}
    assert error.headers == {}


def test_the_message_builder_is_the_builders_message() -> None:
    assert errors.project_closed_message("archived") == errors.project_closed("archived").message


@pytest.mark.parametrize("state", CLOSED_STATES)
def test_require_open_raises_for_every_closed_state(state: str) -> None:
    with pytest.raises(errors.ApiError) as raised:
        errors.require_open(state)
    assert (raised.value.status, raised.value.code) == (409, "project_closed")
    assert raised.value.message == f"the project is {state}"


@pytest.mark.parametrize("state", [s for s in STATES if s not in CLOSED_STATES])
def test_require_open_passes_every_other_state(state: str) -> None:
    errors.require_open(state)
