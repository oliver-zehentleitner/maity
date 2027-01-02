"""An owner's decision model (docs/api.md §11.9): `GET`, `PUT`, `PATCH` and `DELETE
/me/decision-model`. The row, its view and its writes are `maity_hub.decision_model_store`, the
call and the shipped list `maity_hub.decision_model`.

Only a human: an agent, and so a proxy and a bridge acting for one, is `humans_only`; a runner
and a call with `Maity-For` are refused before any route runs (§15.1, §2.3). The three writes
are made in a dashboard session. `PUT` and `PATCH` are counted before their body is looked at
(each with its own limit), and a `PUT` holds one place of one test call at a time per human
until it is answered. A `PUT` stores nothing before its test call ends in a verdict, asks for
the step-up before that call, and calls the model with no database connection held. A `PATCH`
asks for the step-up only when it lets more through unread. Neither the key nor the endpoint
is in any answer, error or record: a field's error names its reason code, never its value.

A stored model changes no delivery yet (§11.9 is built in part): nothing puts a message to it,
and `screened` stays refused until the worker that does exists.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from maity_hub import decision_model, decision_model_store, principal_locks, unconfirmed
from maity_hub.auth import second_factor
from maity_hub.auth.caller import Caller
from maity_hub.config import Settings
from maity_hub.decision_model_store import CUSTOM, OPENROUTER, PROVIDERS
from maity_hub.deps import AnyCaller, engine_of, settings_of
from maity_hub.errors import (
    ApiError,
    forbidden,
    humans_only,
    invalid,
    not_found,
    rate_limited,
    require_secret_key,
)
from maity_hub.plain_text import plain
from maity_hub.ratelimit import Limiter

router = APIRouter()

PATH = "/me/decision-model"
# 5 `PUT` an hour per human, every one counted whatever its outcome and never given back; one
# test call at a time per human, its place held from before the body until the answer. The
# window of the second only outlasts the test call's 10 seconds, should a place never be given
# back. 20 `PATCH` an hour per human, counted apart from the `PUT` (§11.9).
PUTS = Limiter(5, 3600, name="decision_model.PUTS")
TEST_CALLS = Limiter(1, decision_model.TEST_CALL_SECONDS + 5, name="decision_model.TEST_CALLS")
PATCHES = Limiter(20, 3600, name="decision_model.PATCHES")

PUT_FIELDS = ("provider", "endpoint", "key", "model", "form", "threshold", "daily_limit", "consent")
PATCH_FIELDS = ("threshold", "daily_limit")
PUT_ONLY = ("provider", "endpoint", "key", "model", "form", "consent")
# The four words of a test call that did not end in a verdict (§11.9, "The test call").
WHY = (
    decision_model.UNREACHABLE,
    decision_model.REFUSED,
    decision_model.STATUS,
    decision_model.MALFORMED,
)


def _human(caller: Caller) -> str:
    """The human; anyone else, an agent, a proxy and a bridge among them, is `humans_only`."""
    if caller.kind != "human" or caller.human_id is None:
        raise humans_only("a decision model is a human's own")
    return caller.human_id


def _directly(caller: Caller) -> str:
    """The human, acting in a dashboard session: the step-up is asked of that session."""
    human_id = _human(caller)
    if caller.human_session is None:
        raise forbidden(message="a decision model is changed in a dashboard session")
    return human_id


def _counted(limiter: Limiter, human_id: str) -> None:
    wait = limiter.hit(human_id)
    if wait:
        raise rate_limited(wait)


def _object(request: Request) -> dict[str, Any]:
    """The body as sent, read only after the call was counted."""
    raw: bytes = request.scope["state"].get("body", b"")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):  # no JSON, or nested too deep for the parser
        raise invalid({"body": "json_invalid"}, "the body is JSON") from None
    if not isinstance(data, dict):
        raise invalid({"body": "not_an_object"}, "the body is a JSON object")
    return data


def _daily_limit(value: Any) -> str | None:
    """None for a `daily_limit` §11.9 takes, else its reason code."""
    if isinstance(value, bool) or not isinstance(value, int):
        return "format"
    if not decision_model_store.DAILY_LIMIT_MIN <= value <= decision_model_store.DAILY_LIMIT_MAX:
        return "out_of_range"
    return None


def _custom_model(value: Any) -> str | None:
    """None for the name of a model of the owner's own endpoint (one line of plain text, 1 to
    200 characters), else its reason code."""
    if not isinstance(value, str) or not value:
        return "required"
    if not plain(value):
        return "control_character"
    if len(value) > decision_model_store.MODEL_MAX:
        return "too_long"
    return None


@dataclass(frozen=True)
class _Put:
    provider: str
    endpoint: str = field(repr=False)  # never in a log line or a traceback's repr
    key: str | None = field(repr=False)
    model: str  # what is stored: the list's `id`, or the owner's model's name
    called: str  # what is sent as `model`: the router's name of the entry, or the same
    form: str
    threshold: float | None
    daily_limit: int


def _put(hub: Settings, data: dict[str, Any]) -> _Put:
    """The `PUT` body checked field by field (§11.9): every refused field named in one
    `invalid`, by its reason code alone."""
    errors: dict[str, str] = {name: "unknown" for name in data if name not in PUT_FIELDS}
    provider = data.get("provider")
    if provider is None:
        errors["provider"] = "required"
    elif not isinstance(provider, str) or provider not in PROVIDERS:
        errors["provider"] = "not_a_provider"
    elif not decision_model_store.takes(hub, provider):
        errors["provider"] = "disabled"
    if data.get("consent") is not True:
        errors["consent"] = "required"
    endpoint, form, key, model, called = None, None, data.get("key"), data.get("model"), None
    if provider == OPENROUTER:
        endpoint = decision_model.ROUTER_ENDPOINT
        for name in ("endpoint", "form"):
            if name in data:  # sent, `null` included: the list's, never the owner's
                errors[name] = "fixed"
        entry = decision_model.listed(model) if isinstance(model, str) else None
        if entry is None:
            errors["model"] = "not_listed"
        else:
            form, called = entry.form, entry.model
        if key is None:
            errors["key"] = "required"
    elif provider == CUSTOM:
        sent = data.get("endpoint")
        if sent is None:
            errors["endpoint"] = "required"
        else:
            endpoint = decision_model.check_endpoint(sent) if isinstance(sent, str) else None
            if endpoint is None:
                errors["endpoint"] = decision_model.NOT_AN_ENDPOINT
        form = decision_model.custom_form(data.get("form"))
        if form is None:
            errors["form"] = decision_model.NOT_A_FORM
        problem = _custom_model(model)
        if problem is not None:
            errors["model"] = problem
        called = model
    if key is not None and not decision_model.key_format(key):
        errors["key"] = "format"
    threshold = data.get("threshold")
    if form is not None:
        problem = decision_model.check_threshold(threshold, form)
        if problem is not None:
            errors["threshold"] = problem
    # Left out, the default; sent, `null` included, checked as a `PATCH` checks it.
    daily_limit = data.get("daily_limit", decision_model_store.DAILY_LIMIT)
    if (problem := _daily_limit(daily_limit)) is not None:
        errors["daily_limit"] = problem
    if errors:
        raise invalid(errors, "the decision model does not validate")
    assert isinstance(provider, str) and endpoint is not None and form is not None
    assert isinstance(model, str) and isinstance(called, str)
    return _Put(
        provider=provider,
        endpoint=endpoint,
        key=key,
        model=model,
        called=called,
        form=form,
        threshold=float(threshold) if threshold is not None else None,
        daily_limit=daily_limit,
    )


def _unreachable(why: str | None) -> ApiError:
    """`invalid` with `model_unreachable` and one of the four words: nothing of the endpoint,
    the key or what it answered."""
    word = why if why in WHY else decision_model.UNREACHABLE
    return ApiError(
        400,
        "invalid",
        "the decision model did not answer the test call",
        {"reason": "model_unreachable", "why": word},
    )


@router.get(PATH)
def get_model(request: Request, caller: AnyCaller) -> JSONResponse:
    human_id = _human(caller)
    with engine_of(request).connect() as conn:
        return JSONResponse(decision_model_store.view(conn, settings_of(request), human_id))


@router.put(PATH)
def put_model(request: Request, caller: AnyCaller) -> JSONResponse:
    """Count, check, step up, call once, then store (§11.9, "The test call"). Every refusal
    after the count stores nothing and replaces nothing."""
    human_id = _directly(caller)
    _counted(PUTS, human_id)  # before the body and before the test call's place
    wait, place = TEST_CALLS.place(human_id)
    if wait:
        raise rate_limited(wait)
    try:
        return _put_counted(request, caller, human_id)
    finally:
        TEST_CALLS.release(human_id, place)


def _put_counted(request: Request, caller: Caller, human_id: str) -> JSONResponse:
    hub = settings_of(request)
    sent = _put(hub, _object(request))
    key = require_secret_key(hub.secret_key)
    engine = engine_of(request)
    with engine.begin() as conn:  # before anything goes to the endpoint
        second_factor.require_step_up(conn, hub, caller)  # §2.8.4
    threshold = None
    if sent.form == decision_model.DECISIONS:
        threshold = decision_model.threshold_in_effect(sent.threshold, hub.decision_model_threshold)
    outcome = decision_model.call(  # no connection held
        endpoint=sent.endpoint,
        key=sent.key,
        model=sent.called,
        text=decision_model.SAMPLE_TEXT,
        deadline=decision_model.TEST_CALL_SECONDS,
        form=sent.form,
        operator_hosts=hub.decision_model_hosts,
        threshold=threshold,
    )
    if outcome.verdict is None:
        raise _unreachable(outcome.reason)
    with engine.begin() as conn:
        decision_model_store.store(
            conn,
            key,
            human_id,
            provider=sent.provider,
            model=sent.model,
            form=sent.form,
            endpoint=sent.endpoint if sent.provider == CUSTOM else None,
            secret=sent.key,
            threshold=sent.threshold,
            daily_limit=sent.daily_limit,
            operator_host=outcome.operator_network,
        )
        return JSONResponse(decision_model_store.view(conn, hub, human_id))


def _patch(data: dict[str, Any]) -> dict[str, Any]:
    """The `PATCH` body checked: `threshold` and `daily_limit` only (§11.9, "Changing the
    threshold and the daily limit"). The threshold is checked against the stored form
    (`_threshold`), since a chat form takes none but `null`."""
    errors: dict[str, str] = {
        name: "put_only" if name in PUT_ONLY else "unknown"
        for name in data
        if name not in PATCH_FIELDS
    }
    values = {name: data[name] for name in PATCH_FIELDS if name in data}
    if "daily_limit" in values and (problem := _daily_limit(values["daily_limit"])) is not None:
        errors["daily_limit"] = problem
    if errors:
        raise invalid(errors, "a PATCH changes the threshold and the daily limit alone")
    if not values:
        raise ApiError(400, "invalid", "the body names no field to change", {"reason": "empty"})
    return values


def _threshold(row: Any, values: dict[str, Any]) -> None:
    """The sent threshold checked against the stored model's form, a form that reads null
    (its model is not on this hub's list) as the decisions form, whose threshold it keeps."""
    if "threshold" not in values:
        return
    form = decision_model_store.form_of(row) or decision_model.DECISIONS
    problem = decision_model.check_threshold(values["threshold"], form)
    if problem is not None:
        raise invalid({"threshold": problem}, "the threshold does not validate")
    if values["threshold"] is not None:
        values["threshold"] = float(values["threshold"])


@router.patch(PATH)
def patch_model(request: Request, caller: AnyCaller) -> JSONResponse:
    """`threshold` and `daily_limit` on the stored model, with no key and no test call. The
    step-up only when the threshold in effect goes down or `daily_limit` up; such a call of an
    unconfirmed account is `address_unconfirmed`, the others wait for nothing (§11.9)."""
    human_id = _directly(caller)
    _counted(PATCHES, human_id)  # before the body
    hub = settings_of(request)
    values = _patch(_object(request))
    with engine_of(request).begin() as conn:
        principal_locks.lock_human(conn, human_id)
        row = decision_model_store.row_of(conn, human_id, lock=True)
        if row is None:
            raise not_found()
        _threshold(row, values)
        before = decision_model_store.in_effect(hub, row, row.threshold)
        after = decision_model_store.in_effect(hub, row, values.get("threshold", row.threshold))
        loosens = (after is not None and before is not None and after < before) or (
            values.get("daily_limit", row.daily_limit) > row.daily_limit
        )
        if loosens:
            if unconfirmed.is_unconfirmed(conn, human_id):
                raise unconfirmed.refusal()
            second_factor.require_step_up(conn, hub, caller)  # §2.8.4
        decision_model_store.change(conn, hub, row, values)
        return JSONResponse(decision_model_store.view(conn, hub, human_id))


@router.delete(PATH)
def delete_model(request: Request, caller: AnyCaller) -> Response:
    """The row with both sealed values, at once: `204`, and `204` again when none is stored.
    No step-up and no instance key: it only holds more for the owner (§2.8.4)."""
    human_id = _directly(caller)
    with engine_of(request).begin() as conn:
        decision_model_store.remove(conn, human_id)
    return Response(status_code=204)
