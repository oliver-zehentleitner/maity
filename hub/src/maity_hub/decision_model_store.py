"""An owner's stored decision model (docs/api.md §11.9): the row, its view, its `status`, and
the writes of `PUT`, `PATCH` and `DELETE /me/decision-model` (`routes.decision_model`).

The key and the endpoint are sealed with the instance key, each in its own column, with the
table, the column and the human's id as associated data (`field`), so a sealed value copied
into another human's row or another column does not open. The row keeps the id of the key it
was sealed with (`key_id`), so a row the key in force cannot open is told by that id without
opening anything (`unreadable`). Nothing here returns, logs or records the key or the
endpoint: the view shows `provider`, `model` and `name`, and the endpoint is opened only to
compare its host with the operator's list (`status`) and, by the route, for the test call.

`status` is worked out at every read, in this order when several apply (the lead's ruling of
2026-12-29): `unreadable`, `disabled`, `rejected`, `active`. A stored model changes no delivery
yet: nothing puts a message to it before the worker of §11.9 exists, and
`chat_access.decision_model_works` stays False until then, so `GET` can read `active` while
nothing is screened.
"""

from __future__ import annotations

import urllib.parse
from datetime import date, timedelta
from typing import Any

from sqlalchemy import Connection, delete, insert, select, update

from maity_hub import clock, decision_model, principal_locks, secretbox
from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.notifications import records

TABLE = "decision_model"
KEY, ENDPOINT = "key_sealed", "endpoint_sealed"
OPENROUTER, CUSTOM = "openrouter", "custom"
PROVIDERS = (OPENROUTER, CUSTOM)
ACTIVE, REJECTED, DISABLED, UNREADABLE = "active", "rejected", "disabled", "unreadable"
DAILY_LIMIT, DAILY_LIMIT_MIN, DAILY_LIMIT_MAX = 500, 1, 10_000
MODEL_MAX = 200  # characters of a `custom` model's name
# The fields of the view, in the contract's order; `configured: false` reads every one null.
FIELDS = (
    "provider",
    "model",
    "name",
    "form",
    "threshold",
    "threshold_set",
    "status",
    "daily_limit",
    "checks",
    "last_failure",
    "set_at",
    "checked_at",
)
# What a `set_at` grows by when the clock has not moved past the stored one.
TICK = timedelta(microseconds=1)


def field(column: str, human_id: str) -> str:
    """The associated data a sealed value of `column` of this human's row is sealed under."""
    return f"{TABLE}:{column}:{human_id}"


def takes(hub: Settings, provider: str) -> bool:
    """Whether the instance takes `provider` (§16.14, `MAITY_DECISION_MODEL`)."""
    return hub.decision_model == "any" or (hub.decision_model == OPENROUTER == provider)


def available(hub: Settings) -> list[dict[str, str]]:
    """What an owner may choose here: the shipped list, `[]` under `off` (§11.9)."""
    if hub.decision_model == "off":
        return []
    return [{"id": entry.id, "name": entry.name} for entry in decision_model.shipped()]


def row_of(conn: Connection, human_id: str, *, lock: bool = False) -> Any:
    query = select(t.decision_model).where(t.decision_model.c.human_id == human_id)
    return conn.execute(query.with_for_update() if lock else query).first()


def form_of(row: Any) -> str | None:
    """The form a call is made in: the stored one for `custom`, the listed entry's for
    `openrouter`, None while the answering hub's list lacks the model."""
    if row.provider == CUSTOM:
        form: str | None = row.form
        return form
    entry = decision_model.listed(row.model)
    return entry.form if entry is not None else None


def in_effect(hub: Settings, row: Any, own: float | None) -> float | None:
    """The threshold in effect with `own` as the owner's, as a `PATCH` compares it: None with
    the chat form, which reads none. A row whose form reads null (its model is not on this
    hub's list) keeps the owner's threshold, in effect again once the model is listed (§11.9),
    so it is compared as the decisions form's."""
    if form_of(row) == decision_model.CHAT:
        return None
    return decision_model.threshold_in_effect(own, hub.decision_model_threshold)


def threshold_shown(hub: Settings, row: Any) -> float | None:
    """`threshold` on `GET`: the one in effect with the decisions form, else null, the chat
    form's and that of a form that reads null alike (§11.9)."""
    if form_of(row) != decision_model.DECISIONS:
        return None
    return decision_model.threshold_in_effect(row.threshold, hub.decision_model_threshold)


def _readable_ids(hub: Settings) -> set[str]:
    keys = (hub.secret_key, hub.secret_key_old)
    return {secretbox.key_id(key) for key in keys if key is not None}


def opened(hub: Settings, row: Any, column: str) -> str | None:
    """The sealed value of `column` as text, None when the row holds none. `SealedError` when
    neither the key in force nor, during a rotation, the previous key opens it."""
    sealed = row._mapping[column]
    if sealed is None:
        return None
    if hub.secret_key is None:
        raise secretbox.SealedError(f"the stored {column} has no instance key to open it")
    name = field(column, row.human_id)
    try:
        return secretbox.open_sealed(hub.secret_key, name, sealed).decode()
    except secretbox.SealedError:
        if hub.secret_key_old is None:
            raise
        return secretbox.open_sealed(hub.secret_key_old, name, sealed).decode()


def status(hub: Settings, row: Any) -> str:
    """`unreadable` when no key the hub holds is the row's (no instance key, or one replaced
    without the old one for the rotation), or when a sealed value of the row does not open
    under its own row and column; `disabled` while the instance does not take the provider,
    the model is not on the shipped list, or the endpoint was stored for a host of the
    operator's list that is no longer on it; `rejected` once a call was answered with a 401;
    else `active`. Nothing opened leaves this function but the endpoint's host, compared."""
    if row.key_id not in _readable_ids(hub):
        return UNREADABLE
    try:
        opened(hub, row, KEY)
        endpoint = opened(hub, row, ENDPOINT)
    except secretbox.SealedError:
        return UNREADABLE
    if row.operator_host:
        host = urllib.parse.urlsplit(endpoint or "").hostname or ""
        if host not in hub.decision_model_hosts:
            return DISABLED
    if not takes(hub, row.provider):
        return DISABLED
    if row.provider == OPENROUTER and decision_model.listed(row.model) is None:
        return DISABLED
    return REJECTED if row.rejected else ACTIVE


def _checks(row: Any, today: date) -> dict[str, Any]:
    used = row.checks_used if row.checks_day == today else 0
    return {"day": today.isoformat(), "used": used}


def _shown(hub: Settings, row: Any) -> dict[str, Any]:
    entry = decision_model.listed(row.model) if row.provider == OPENROUTER else None
    shown_threshold = threshold_shown(hub, row)
    failure = None
    if row.last_failure_reason is not None:
        failure = {
            "reason": row.last_failure_reason,
            "at": clock.rfc3339_or_none(row.last_failure_at),
        }
    return {
        "configured": True,
        "provider": row.provider,
        "model": row.model,
        "name": entry.name if entry is not None else None,
        "form": form_of(row),
        "threshold": shown_threshold,
        "threshold_set": shown_threshold is not None and row.threshold is not None,
        "status": status(hub, row),
        "daily_limit": row.daily_limit,
        "checks": _checks(row, clock.now().date()),
        "last_failure": failure,
        "set_at": clock.rfc3339(row.set_at),
        "checked_at": clock.rfc3339_or_none(row.checked_at),
    }


def view(conn: Connection, hub: Settings, human_id: str) -> dict[str, Any]:
    """`GET /me/decision-model`: the stored model, or `configured: false` with every other
    field null; `available` in either case. Never the key or the endpoint."""
    row = row_of(conn, human_id)
    if row is None:
        shown: dict[str, Any] = {"configured": False, **dict.fromkeys(FIELDS)}
    else:
        shown = _shown(hub, row)
    return {**shown, "available": available(hub)}


def exported(conn: Connection, hub: Settings, human_id: str) -> dict[str, Any] | None:
    """The export's `decision_model` (§2.9): the view without `available`, None when none is
    stored. Never the key or the endpoint."""
    row = row_of(conn, human_id)
    return _shown(hub, row) if row is not None else None


# --- writing ---------------------------------------------------------------------------------


def store(
    conn: Connection,
    key: bytes,
    human_id: str,
    *,
    provider: str,
    model: str,
    form: str | None,
    endpoint: str | None,
    secret: str | None,
    threshold: float | None,
    daily_limit: int,
    operator_host: bool,
) -> Any:
    """Store a model the test call answered, in place of the stored one: sealed with `key`, the
    new `set_at` past the one it replaces, the day's count kept over a replacement (the lead's
    ruling of 2026-12-29), and the record `set` or `replaced`. Under the human's lock, so two
    `PUT`s store one after the other. Returns the row as stored."""
    principal_locks.lock_human(conn, human_id)
    old = row_of(conn, human_id, lock=True)
    now = clock.now()
    set_at = now if old is None or now > old.set_at else old.set_at + TICK
    values = {
        "provider": provider,
        "model": model,
        "form": form if provider == CUSTOM else None,
        ENDPOINT: (
            secretbox.seal(key, field(ENDPOINT, human_id), endpoint.encode())
            if endpoint is not None
            else None
        ),
        KEY: (
            secretbox.seal(key, field(KEY, human_id), secret.encode())
            if secret is not None
            else None
        ),
        "key_id": secretbox.key_id(key),
        "operator_host": operator_host,
        "threshold": threshold,
        "daily_limit": daily_limit,
        "rejected": False,
        "last_failure_reason": None,
        "last_failure_at": None,
        "set_at": set_at,
        "checked_at": set_at,  # the test call ended in a verdict
    }
    if old is None:
        conn.execute(insert(t.decision_model).values(human_id=human_id, **values))
    else:
        conn.execute(
            update(t.decision_model).where(t.decision_model.c.human_id == human_id).values(values)
        )
    change = "set" if old is None else "replaced"
    records.decision_model_changed(conn, human_id, change, provider, model)
    return row_of(conn, human_id)


def change(
    conn: Connection, hub: Settings, row: Any, values: dict[str, Any]
) -> list[tuple[str, Any, Any]]:
    """`PATCH`: store `values` (`threshold`, `daily_limit`) on the locked `row` as sent, and
    write one record for each field whose value in effect changed, with `from` and `to`.
    Returns those changes as (field, from, to). `set_at` stays (§11.9)."""
    changed: list[tuple[str, Any, Any]] = []
    if "threshold" in values:
        before = in_effect(hub, row, row.threshold)
        after = in_effect(hub, row, values["threshold"])
        if before != after:
            changed.append(("threshold", before, after))
    if "daily_limit" in values and values["daily_limit"] != row.daily_limit:
        changed.append(("daily_limit", row.daily_limit, values["daily_limit"]))
    conn.execute(
        update(t.decision_model).where(t.decision_model.c.human_id == row.human_id).values(values)
    )
    for name, before, after in changed:
        records.decision_model_changed(
            conn, row.human_id, name, row.provider, row.model, before=before, after=after
        )
    return changed


def remove(conn: Connection, human_id: str) -> bool:
    """`DELETE`: the row with both sealed values, at once, and the record `removed`; False and
    no record when none was stored. Needs no instance key."""
    principal_locks.lock_human(conn, human_id)
    row = row_of(conn, human_id, lock=True)
    if row is None:
        return False
    conn.execute(delete(t.decision_model).where(t.decision_model.c.human_id == human_id))
    records.decision_model_changed(conn, human_id, "removed", row.provider, row.model)
    return True
