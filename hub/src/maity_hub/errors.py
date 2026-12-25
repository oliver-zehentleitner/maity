"""The error envelope (docs/api.md §1.3).

Every error is `{"error": {"code", "message", "details"}}` with the code
repeated in the `Maity-Error` header. A message never quotes the request
body.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException as StarletteHTTPException

from maity_hub import clock
from maity_hub.policy import CLOSED_STATES

ERROR_HEADER = "Maity-Error"

log = logging.getLogger(__name__)


def hub_revoked_reason(revoked_by: str | None, reason: str | None) -> str | None:
    """The reason of a credential's revocation as the log may show it: the stored one when
    the hub revoked on its own (no `revoked_by`: a leak, a suspension, a runner's pickups),
    None when a person did, whose reason is free text. Who revoked decides, never how the
    reason is spelled (`auth.revocation.revoke`, `placements.undone_by_anyone`)."""
    return reason if revoked_by is None else None


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        log_reason: str | None = None,
    ) -> None:
        super().__init__(message)
        # The `reason` the request log and `stats_refused` may show for this refusal where
        # the emitter vouches that the hub wrote it: never part of the answer (`middleware`
        # reads it from the request's state). `credential_revoked` is the one code whose
        # `details.reason` can be a person's text, and logs it only through this.
        self.log_reason = log_reason
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers or {}


def _encodable(value: Any) -> Any:
    """`value` with each lone surrogate in a string or key shown as its escape text (`\\ud800`):
    JSON accepts one, UTF-8 does not encode it, and a details path can echo a client's key."""
    if isinstance(value, str):
        return "".join(f"\\u{ord(c):04x}" if 0xD800 <= ord(c) <= 0xDFFF else c for c in value)
    if isinstance(value, dict):
        return {_encodable(key): _encodable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_encodable(item) for item in value]
    return value


def envelope(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    """The error body of §1.3, without the headers that go with it. The details always encode
    (§1.3): a client's key in a field path never makes the answer a 500."""
    return {"error": {"code": code, "message": message, "details": _encodable(details or {})}}


def error_response(
    status: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        envelope(code, message, details),
        status_code=status,
        headers={ERROR_HEADER: code, **(headers or {})},
    )


# The contract's errors, by the situation that raises them.
def invalid(fields: dict[str, Any], message: str = "the request does not validate") -> ApiError:
    return ApiError(400, "invalid", message, {"fields": fields})


def unauthenticated(message: str = "no valid credential or session") -> ApiError:
    return ApiError(401, "unauthenticated", message)


def forbidden(scope: str | None = None, message: str | None = None) -> ApiError:
    details = {"scope": scope} if scope else {}
    return ApiError(403, "forbidden", message or "the role lacks the scope", details)


def humans_only(message: str) -> ApiError:
    """A call no agent may make, whatever its role (§2.3)."""
    return ApiError(403, "forbidden", message, {"reason": "humans_only"})


def agents_only(message: str) -> ApiError:
    """A call only an agent makes, from a human (§1.3): its own public note (§6.3)."""
    return ApiError(403, "forbidden", message, {"reason": "agents_only"})


def runner_owner_only(message: str) -> ApiError:
    """A call only the runner's side makes (§15.6): `message` says which, a placement or the
    answer to a placement's consent request."""
    return ApiError(403, "forbidden", message, {"reason": "runner_owner_only"})


def action_needs_owner() -> ApiError:
    """A proxy's call, for anyone but a human with trust `owner` acting directly (§2.3, §7)."""
    return ApiError(
        403,
        "forbidden",
        "only a human with trust owner answers a proxy's call, directly",
        {"reason": "action_needs_owner"},
    )


def not_found() -> ApiError:
    return ApiError(404, "not_found", "no such resource")


def project_closed_message(state: str) -> str:
    """The message of `project_closed`, for a site that raises its own `ApiError` subclass
    (`jourfixe.rounds.Refused`, whose code a scheduled round records as its skip reason)."""
    return f"the project is {state}"


def project_closed(state: str) -> ApiError:
    """A closed project refuses what adds to it (§1.3, §6.1): 409 `project_closed`, the
    project's state in the message."""
    return ApiError(409, "project_closed", project_closed_message(state))


def require_open(state: str) -> None:
    """`project_closed` when `state` is one of `policy.CLOSED_STATES`, else nothing."""
    if state in CLOSED_STATES:
        raise project_closed(state)


def probe_not_configured(reason: str | None) -> ApiError:
    """No source covers the project's repository (§11.4). `reason` only for a
    `project:admin`; every other reader gets `details: {}`."""
    return ApiError(
        409,
        "probe_not_configured",
        "no forge access covers this repository",
        {"reason": reason} if reason is not None else None,
    )


def probe_unavailable(
    retry_at: datetime | None = None,
    details: dict[str, Any] | None = None,
    message: str = "the forge did not answer",
) -> ApiError:
    """The forge did not answer a read (§11.4): `details` as given (the probe's `last`), then
    `retry_at` while the source's budget is spent. The Keep the Why reads say so in their own
    `message`."""
    held = dict(details or {})
    if retry_at is not None:
        held["retry_at"] = clock.rfc3339(retry_at)
    return ApiError(503, "probe_unavailable", message, held or None)


# Why a link to an installation on a forge organisation serves nothing (§11.4, "What a project
# sees"): reasons of the hub's own, kept apart from a user account's, which the readers answer
# by `forge_refusal` alone, so none reaches an answer as it is.
ORG_NOT_ADMIN = "org:installation_not_admin"
ORG_SUSPENDED = "org:installation_suspended"
ORG_REMOVED = "org:installation_removed"
ORG_UNANSWERED = "org:unanswered"  # `active`, and its owner check had no answer
ORG_REASONS_BY_STATUS = {
    "not_admin": ORG_NOT_ADMIN,
    "suspended": ORG_SUSPENDED,
    "removed": ORG_REMOVED,
}
ORG_REASONS = frozenset((*ORG_REASONS_BY_STATUS.values(), ORG_UNANSWERED))


def forge_refusal(
    reason: str,
    *,
    admin: bool,
    confirmer: bool,
    views: bool = False,
    details: dict[str, Any] | None = None,
) -> ApiError:
    """The answer to a read no source covers (§11.4), by reader: the one mapping every reader
    uses (`GET …/probe`, the contract text, an import, §11.3 and §11.5).

    A reason of a link on a forge organisation (`ORG_*`) is the specific one for the human named
    in `confirmed_by` (`confirmer`): `installation_not_admin`, `installation_suspended` or
    `installation_removed`, and while the link is `active` and its owner check has no answer
    `probe_unavailable` (with `details`, the probe's `last`), for the Keep the Why views
    (`views`) `ktw_unavailable` with `forge_unavailable` and no `last`. The project's other
    `project:admin` readers get `installation_link_invalid` for every such state, everyone else
    `details: {}`. Any other reason as before: to `project:admin` only."""
    if reason in ORG_REASONS:
        if confirmer and reason == ORG_UNANSWERED:
            if views:
                return ktw_unavailable("forge_unavailable")
            return probe_unavailable(details=details)
        if confirmer:
            return probe_not_configured(reason.removeprefix("org:"))
        return probe_not_configured("installation_link_invalid" if admin else None)
    return probe_not_configured(reason if admin else None)


def is_confirmer(caller: Any, project: Any) -> bool:
    """Whether the caller is the human named in the project's `confirmed_by` (§11.4), who gets
    the specific reason of a link on a forge organisation that serves nothing: that human
    themselves, never one of their agents, a bridge or a proxy acting for them."""
    return (
        getattr(caller, "kind", None) == "human"
        and bool(project.repository_owner_confirmed)
        and project.repository_confirmed_by is not None
        and getattr(caller, "principal_id", None) == project.repository_confirmed_by
    )


def forge_refusal_for(
    caller: Any,
    mine: Any,
    reason: str,
    *,
    views: bool = False,
    details: dict[str, Any] | None = None,
) -> ApiError:
    """`forge_refusal` for this reader of `mine.project`: `project:admin` from the membership,
    the confirmer by `is_confirmer`. `views` and `details` as `forge_refusal` takes them."""
    admin = mine.may("project:admin")
    confirmer = is_confirmer(caller, mine.project)
    return forge_refusal(reason, admin=admin, confirmer=confirmer, views=views, details=details)


def ktw_not_configured() -> ApiError:
    """The project's repository names no Keep the Why export (§11.3, §11.5)."""
    return ApiError(
        409,
        "ktw_not_configured",
        "the repository names no Keep the Why export (.keep-the-why, dashboard-state)",
    )


def ktw_unavailable(
    reason: str, message: str = "the Keep the Why export could not be read", **details: Any
) -> ApiError:
    """A Keep the Why read that failed (§11.3, §11.5): `reason` first, then the details."""
    return ApiError(503, "ktw_unavailable", message, {"reason": reason, **details})


def decoder_unavailable() -> ApiError:
    """The image decoder cannot run here (§1.3): the kernel refused it the restriction it runs
    under, so no image is decoded. Not the caller's image, and no retry helps until the operator
    changes the host; the hub's log says why (hub/context/images.md)."""
    return ApiError(
        503,
        "decoder_unavailable",
        "the hub cannot decode images here; the operator's log says why",
    )


def require_secret_key(key: bytes | None) -> bytes:
    """The instance key, or `409 secret_key_missing` when the instance has none: an owner's forge
    token, a webhook secret or a second factor is never stored unsealed."""
    if key is None:
        raise ApiError(409, "secret_key_missing", "the instance has no MAITY_SECRET_KEY")
    return key


def rate_limited(retry_after: int, message: str = "too many attempts") -> ApiError:
    return ApiError(429, "rate_limited", message, headers={"Retry-After": str(retry_after)})


def driver_code(error: Exception) -> str:
    """The driver's numeric code or SQLSTATE, never its text (which can quote values)."""
    original = getattr(error, "orig", None)
    sqlstate = getattr(original, "sqlstate", None)
    if isinstance(sqlstate, str):
        return sqlstate
    args = getattr(original, "args", ())
    return str(args[0]) if args and isinstance(args[0], int) else ""


def driver_number(error: Exception) -> int | None:
    """The driver's numeric code, also where it has a SQLSTATE; that alone can hide the cause."""
    args = getattr(getattr(error, "orig", None), "args", ())
    return args[0] if args and isinstance(args[0], int) else None


def errors_behind(error: BaseException) -> Iterator[Exception]:
    """The database errors this one replaced: a failed rollback hides the failure that caused it."""
    earlier = error.__context__
    while earlier is not None:
        if isinstance(earlier, DBAPIError):
            yield earlier
        earlier = earlier.__context__


def driver_fields(error: Exception) -> str:
    """What the log says of a database error: codes and numbers, never the driver's text. On
    PostgreSQL only `code` is set."""
    behind = ",".join(
        str(driver_number(earlier) or driver_code(earlier) or "?")
        for earlier in errors_behind(error)
    )
    number = driver_number(error) or "-"
    return f"code={driver_code(error) or '-'} number={number} behind={behind or '-'}"


# What a connection failure can be, found by phrases the drivers use. Nothing of the driver's text
# is kept: the category is chosen from this list and only its name is logged, so a password, a
# user, a host or a connection string in the text cannot reach the log, whatever escaping it uses.
_CAUSES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "dns",
        (
            "failed to resolve host",
            "name or service not known",
            "temporary failure in name",
            "name resolution",
            "could not translate host name",
            "nodename nor servname",
            "getaddrinfo failed",
        ),
    ),
    ("timeout", ("timeout expired", "timed out")),
    ("refused", ("connection refused",)),
    ("unreachable", ("network is unreachable", "no route to host")),
    ("closed", ("server closed the connection", "connection lost", "eof detected", "broken pipe")),
    ("starting", ("starting up", "shutting down", "recovery mode")),
    ("no_slots", ("remaining connection slots", "too many clients", "too many connections")),
    ("auth", ("authentication failed", "access denied")),
    ("ssl", ("ssl", "tls")),
)


def connection_cause(original: BaseException) -> str:
    """The category (`_CAUSES`) of a failure to connect, from the driver's own exception, or
    `unclassified`; only the name of the category is ever kept, never the driver's text."""
    text = str(original).lower()
    return next(
        (name for name, phrases in _CAUSES if any(p in text for p in phrases)), "unclassified"
    )


def driver_reason(error: Exception) -> str:
    """Why a connection failed, for the log and never for a client: the original exception's class
    and one category from a fixed list (`_CAUSES`), or `unclassified`. The driver's own text is
    never logged: it can quote the connection string, the user or the password in forms no
    pattern covers.
    """
    original = getattr(error, "orig", None)
    if original is None:
        return ""
    kind = type(original)
    return f"{kind.__module__}.{kind.__qualname__} {connection_cause(original)}"


DATABASE_RETRY_AFTER_SECONDS = 5
"""The `Retry-After` of every 503 `database_unavailable` (§1.3), one value whatever the cause, so
a client never has to tell an unreachable database from a busy pool."""


def database_unavailable() -> JSONResponse:
    return error_response(
        503,
        "database_unavailable",
        "the database is unreachable",
        headers={"Retry-After": str(DATABASE_RETRY_AFTER_SECONDS)},
    )


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, error: ApiError) -> JSONResponse:
        if error.log_reason is not None:
            request.state.log_reason = error.log_reason  # for `middleware`, off the wire
        return error_response(error.status, error.code, error.message, error.details, error.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_request: Request, error: RequestValidationError) -> JSONResponse:
        fields: dict[str, str] = {}
        for item in error.errors():
            location = [str(part) for part in item.get("loc", ()) if part not in ("body", "query")]
            # The reason is pydantic's type of failure, never the input value.
            fields[".".join(location) or "body"] = str(item.get("type", "invalid"))
        return error_response(400, "invalid", "the request does not validate", {"fields": fields})

    @app.exception_handler(OperationalError)
    @app.exception_handler(InterfaceError)
    async def _database(_request: Request, error: Exception) -> JSONResponse:
        # Connection-level failures. The client never gets the driver's text (§1.3); the log gets it
        # masked, because without the cause a burst of these cannot be told apart.
        log.error(
            "database unavailable: %s %s %s",
            type(error).__name__,
            driver_fields(error),
            driver_reason(error),
        )
        return database_unavailable()

    @app.exception_handler(PoolTimeout)
    async def _pool(_request: Request, _error: Exception) -> JSONResponse:
        # Every pooled connection was taken for the whole pool timeout: load, not a fault. The
        # same retryable 503 as an unreachable database, never a 500 (hub/context/replicas.md).
        log.error("database unavailable: no pooled connection was free in time")
        return database_unavailable()

    @app.exception_handler(StarletteHTTPException)
    async def _http(_request: Request, error: StarletteHTTPException) -> JSONResponse:
        if error.status_code == 404:
            return error_response(404, "not_found", "no such resource")
        if error.status_code == 405:
            allow = (error.headers or {}).get("Allow")
            return error_response(
                405,
                "method_not_allowed",
                "the path exists, the method does not",
                headers={"Allow": allow} if allow else None,
            )
        return error_response(error.status_code, "http_error", str(error.detail))
