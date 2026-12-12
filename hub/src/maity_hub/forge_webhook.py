"""The forge webhook (docs/api.md §17.4): a signed trigger that makes the probe look now.

`POST /api/v1/projects/{owner}/{slug}/forge/webhook` carries no credential and no cookie; the
forge signs the body with the project's secret (`X-Hub-Signature-256`). It is handled
here, from the middleware, before the body is read: an unknown project, one without a
secret, a body declared over the cap and the limits answer first, so junk cannot make
the hub read a megabyte per attempt. Every refusal looks the same for every slug
(`webhook_signature`, `payload_too_large`, or `rate_limited` past a limit), so the path
tells nobody whether a project exists or has a secret.

The body is a trigger, never a fact: a `pull_request` closed or a `deployment_status`
queues a read by the probe worker, which announces what the forge itself says.

GitLab (§17.4.1) delivers on the same route, told apart by its headers alone: one
`X-Gitlab-Token`, which is the secret itself, and no `X-Hub-Signature-256`. A verified
delivery for a project the hub does not read as that delivery's forge is `409
probe_not_configured` before its body is parsed; a GitLab delivery whose body names
another project is ignored. What a GitLab delivery queues goes through the same worker
jobs as GitHub's (`merges_now`, `deploy_now`, `report_stored`), which the probe answers with
the project's GitLab reads (`gitlab_probe.Reader`), the grant asked again before every request.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
from typing import Any, TypeGuard

from sqlalchemy import Connection, Engine, delete, insert, select, update
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from maity_hub import body as body_reader
from maity_hub import (
    cards,
    clock,
    events,
    forge,
    forge_project_tokens,
    namespace,
    secretbox,
    ticker,
)
from maity_hub import tables as t
from maity_hub.errors import ApiError, error_response
from maity_hub.ratelimit import Limiter, Mark

log = logging.getLogger(__name__)

# `<owner>/<slug>` (§6.25): the address a forge is given.
PATH = re.compile(
    r"^/api/v1/projects/([a-z0-9][a-z0-9-]{1,30}/[a-z0-9][a-z0-9-]{1,62})/forge/webhook$"
)
BODY_CAP = 1024 * 1024
FIELD = "forge_webhook.secret"


def field(project_id: str) -> str:
    """The associated data of a project's sealed secret: the field and the project, so a
    value copied into another field or another project's row does not open."""
    return f"{FIELD}:{project_id}"


# The forge's delivery id, kept as `origin.delivery` (§17.4) only in this shape; GitHub's
# is a UUID. Anything else is stored as null: the header is the sender's to fill.
DELIVERY = re.compile(r"^[A-Za-z0-9-]{1,64}$")
# §17.4: 60 verified deliveries a minute per project; 60 unverified requests a minute
# per slug and source address (`UNVERIFIED`) and per source address (`NOBODY`), taken
# by every request before its body and given back only once it verifies.
VERIFIED = Limiter(60, 60, name="forge_webhook.VERIFIED")
UNVERIFIED = Limiter(60, 60, name="forge_webhook.UNVERIFIED")
NOBODY = Limiter(60, 60, name="forge_webhook.NOBODY")


def matches(scope: Scope) -> bool:
    return scope.get("method") == "POST" and bool(PATH.match(str(scope.get("path", ""))))


def _headers(scope: Scope, name: bytes) -> list[str]:
    return [
        bytes(value).decode("latin-1")
        for key, value in scope.get("headers", [])
        if key.lower() == name
    ]


def _header(scope: Scope, name: bytes) -> str | None:
    found = _headers(scope, name)
    return found[0] if found else None


def _declared(scope: Scope) -> int | None:
    """The one declared Content-Length, or None when it is missing, repeated or no number."""
    found = _headers(scope, b"content-length")
    if len(found) != 1 or not found[0].isdigit():
        return None
    return int(found[0])


def _lookup(engine: Engine, slug: str, key: bytes) -> tuple[Any, bytes] | None:
    """The project and its opened secret; None for no project, no secret or a secret the
    key does not open, which all answer alike (§17.4). `slug` is a full name, current or an
    alias (§6.25)."""
    with engine.connect() as conn:
        project = namespace.resolve(conn, slug)
        if project is None:
            return None
        hook = conn.execute(
            select(t.forge_webhook).where(t.forge_webhook.c.project_id == project.id)
        ).first()
    if hook is None:
        return None
    try:
        # Either key during a rotation (hub/context/secrets.md).
        return project, secretbox.open_either(key, field(project.id), hook.secret_sealed)
    except secretbox.SealedError:
        # Fail loud: the hook verifies nothing until its secret is rotated (§16.2's rule).
        log.error(
            "forge webhook of %s: the stored secret does not open with MAITY_SECRET_KEY",
            project.slug,
        )
        return None


def _limited(seconds: int) -> Any:
    return error_response(
        429, "rate_limited", "too many requests", {}, {"Retry-After": str(seconds)}
    )


def _refused() -> Any:
    return error_response(401, "webhook_signature", "the delivery is not signed for this hook", {})


def _too_large() -> Any:
    return error_response(
        413, "payload_too_large", "the body is over 1 MiB or declares no length", {}
    )


async def _answer(response: Any, scope: Scope, receive: Receive, send: Send) -> int:
    await response(scope, receive, send)
    return int(response.status_code)


def _places(source: str, bucket: str) -> tuple[int, Mark, Mark]:
    """Both places or neither: a full slug bucket keeps the address place free."""
    wait, address_mark = NOBODY.place(source)
    bucket_mark = None
    if not wait:
        wait, bucket_mark = UNVERIFIED.place(bucket)
        if wait:
            NOBODY.release(source, address_mark)
    return wait, address_mark, bucket_mark


def _verified(
    source: str, address_mark: Mark, bucket: str, bucket_mark: Mark, project_id: str
) -> int:
    """This request's own places back, by their marks: after a body read that outlasted the
    window they are gone already, and nobody else's is freed instead. Then the verified
    delivery's own limit."""
    NOBODY.release(source, address_mark)
    UNVERIFIED.release(bucket, bucket_mark)
    return VERIFIED.hit(project_id)


async def handle(
    scope: Scope, receive: Receive, send: Send, engine: Engine, key: bytes | None
) -> int:
    """Answer one delivery; returns the status for the request log.

    Every slug is treated the same until the signature verifies, so neither an answer,
    a limit nor a held-back body tells a project that exists from one that does not.
    Every request first takes a place in the bucket of its source address (`NOBODY`)
    and in the bucket of its slug and address (`UNVERIFIED`), answered `rate_limited`
    at once when either is full, holding neither then; then reads its declared body
    (at most 1 MiB); then is refused, or verified. Only a verified delivery gets its
    two places back, its own and not the newest, so the bodies read at once stay
    bounded per address and per slug and address. The accepted cost: failing
    deliveries from one forge address can delay a verified one from the same
    address, which the probe then catches up on its interval."""
    slug = PATH.match(str(scope["path"])).group(1)  # type: ignore[union-attr]
    source = scope["state"]["origin"].limit_key
    bucket = f"{slug}|{source}"
    # The limiters write `shared_counts` on PostgreSQL: off the event loop.
    wait, address_mark, bucket_mark = await run_in_threadpool(_places, source, bucket)
    if wait:
        return await _answer(_limited(wait), scope, receive, send)
    declared = _declared(scope)
    if declared is None or declared > BODY_CAP:
        return await _answer(_too_large(), scope, receive, send)
    found = await run_in_threadpool(_lookup, engine, slug, key) if key is not None else None
    read = await body_reader.read(receive, BODY_CAP)
    if read is body_reader.TIMED_OUT:
        return await _answer(body_reader.timed_out(), scope, receive, send)
    if read is body_reader.TOO_LARGE:
        return await _answer(_too_large(), scope, receive, send)
    if not isinstance(read, bytes):
        return 499  # the client went away
    if found is None:
        # Nothing to check against: refused like a wrong signature, after the body.
        return await _answer(_refused(), scope, receive, send)
    project, secret = found
    sender = _verifies(scope, secret, read)
    if sender is None:
        return await _answer(_refused(), scope, receive, send)
    wait = await run_in_threadpool(_verified, source, address_mark, bucket, bucket_mark, project.id)
    if wait:
        await run_in_threadpool(_record, engine, project.id, "rate_limited")
        return await _answer(_limited(wait), scope, receive, send)
    # Before the body is parsed: a project the hub does not read as this forge (§17.4.1).
    reason = unread_reason(sender, project, _forge_hosts(scope))
    if reason is not None:
        await run_in_threadpool(_record, engine, project.id, "not_read")
        return await _answer(_not_read(reason), scope, receive, send)
    if sender == GITLAB:
        result = await run_in_threadpool(_dispatch_gitlab, scope, engine, key, project, read)
    else:
        result = _dispatch(scope, project, read)
    if result == "invalid":
        await run_in_threadpool(_record, engine, project.id, "ignored")
        return await _answer(
            error_response(400, "invalid", "the body is not a JSON object", {"fields": {}}),
            scope,
            receive,
            send,
        )
    await run_in_threadpool(_record, engine, project.id, result)
    return await _answer(JSONResponse({}, status_code=202), scope, receive, send)


GITHUB = "github"
GITLAB = "gitlab"


def _verifies(scope: Scope, secret: bytes, body: bytes) -> str | None:
    """Which forge sent a delivery that verifies, told by its headers alone (§17.4.1); None
    for one that does not. One `X-Gitlab-Token` and no `X-Hub-Signature-256` is GitLab's: it
    verifies when the header is the secret itself, compared in constant time. A repeated
    token, or a token beside a signature, verifies as neither. Anything else is GitHub's,
    with exactly one signature over the body."""
    tokens = _headers(scope, b"x-gitlab-token")
    signatures = _headers(scope, b"x-hub-signature-256")
    if tokens:
        if len(tokens) != 1 or signatures:
            return None
        # The header was decoded as latin-1 (`_headers`): its bytes as the forge sent them.
        return GITLAB if hmac.compare_digest(tokens[0].encode("latin-1"), secret) else None
    expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    # One signature or none: with two, which one the forge meant is anyone's guess.
    if len(signatures) != 1 or not hmac.compare_digest(signatures[0].encode(), expected.encode()):
        return None
    return GITHUB


def _forge_hosts(scope: Scope) -> tuple[tuple[str, str], ...]:
    """The operator's read list `MAITY_FORGE_HOSTS` (§16.14), as the app's forge access holds
    it; empty without one."""
    access = getattr(getattr(scope.get("app"), "state", None), "forge_access", None)
    return tuple(getattr(access, "forge_hosts", ()) or ())


def unread_reason(sender: str, project: Any, hosts: tuple[tuple[str, str], ...]) -> str | None:
    """Why the hub does not read a verified delivery's project as the forge that sent it
    (§17.4.1), None when it does. A GitLab delivery: `host_not_listed` for a GitLab host the
    operator does not list, `forge_not_gitlab` for a project on GitHub or another forge, or
    without a repository. A GitHub delivery: `forge_not_github` for a GitLab project only;
    every other project keeps §17.4's handling."""
    url = project.repository_url
    if sender == GITHUB:
        return "forge_not_github" if forge.gitlab_project(url, hosts) else None
    if url is not None and forge.gitlab_project(url, hosts):
        return None
    settings = project.settings if isinstance(project.settings, dict) else {}
    setting = settings.get("repository_forge")
    if url is not None and forge.gate_reason(url, hosts, setting) == forge.HOST_NOT_LISTED:
        return forge.HOST_NOT_LISTED
    return "forge_not_gitlab"


def _not_read(reason: str) -> Any:
    """Only a sender that holds the secret gets here, so the reason is told (§17.4.1)."""
    return error_response(
        409, "probe_not_configured", "no forge access covers this repository", {"reason": reason}
    )


def delivery_id(scope: Scope, header: bytes = b"x-github-delivery") -> str | None:
    value = _header(scope, header)
    return value if value is not None and DELIVERY.fullmatch(value) else None


def _payload(body: bytes) -> dict[str, Any] | None:
    """The body as a JSON object, None when it is not one."""
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):  # nested too deep for the parser: no object either
        return None
    return payload if isinstance(payload, dict) else None


def _object(payload: dict[str, Any], name: str) -> dict[str, Any]:
    found = payload.get(name)
    return found if isinstance(found, dict) else {}


def _dispatch(scope: Scope, project: Any, body: bytes) -> str:
    """Queue the probe's read for what the delivery names; `ok`, `ignored`, or `invalid`
    for a body that is not a JSON object."""
    kind = _header(scope, b"x-github-event")
    delivery = delivery_id(scope)
    worker = getattr(getattr(scope.get("app"), "state", None), "probe", None)
    if kind == "ping":
        return "ok"
    payload = _payload(body)
    if payload is None:
        return "invalid"
    if worker is None or not ticker.settings(project)["enabled"]:
        return "ignored"  # the hub announces only what it observed itself
    if kind == "pull_request" and payload.get("action") == "closed":
        number = _object(payload, "pull_request").get("number")
        worker.merges_now(project.id, delivery, number if isinstance(number, int) else None)
        return "ok"
    if kind == "deployment_status":
        deployment_id = _object(payload, "deployment").get("id")
        if isinstance(deployment_id, int):
            worker.deploy_now(project.id, deployment_id, delivery)
            return "ok"
    return "ignored"


# --- GitLab (§17.4.1) ----------------------------------------------------------------------

# `X-Gitlab-Event` -> the body's `object_kind` that must agree with it; any other event is
# ignored (`Pipeline Hook` and `Push Hook` included).
GITLAB_EVENTS = {"Merge Request Hook": "merge_request", "Deployment Hook": "deployment"}


def same_repository(given: Any, stored: str | None) -> bool:
    """Whether the body's project URL is the project's `repository.url`: both as §6.1 stores
    a URL (scheme and host in lower case, one trailing `/` and a lower-case `.git` dropped),
    the path ignoring case. The stored one is normalised too: a URL stored before §6.1's
    normalisation keeps its trailing `/` or `.git` as written. A missing or malformed URL
    matches nothing."""
    if not isinstance(given, str) or stored is None:
        return False
    try:
        candidate = forge.stored_repository_url(given)
        own = forge.stored_repository_url(stored)
    except forge.RepositoryURLError:
        return False
    return candidate.lower() == own.lower()


def gitlab_log_url(value: Any, repository_url: str | None) -> str | None:
    """A GitLab deploy's `log_url` (the job page, §17.4.1): kept only when it is one `https`
    URL of at most 2048 characters (§17.1) on the project's own host, else None. The host is
    compared as the whole authority, so a user part or a port is another host. For the
    deploy read that announces what it observes. Only ASCII is compared, before any case
    folding (`str.lower` maps U+212A KELVIN SIGN to `k`, as §6.1's check guards), and a
    repository URL that names no host matches nothing."""
    if not ticker.https_url(value) or not repository_url:
        return None
    if not str(value)[: len("https://")].isascii():
        return None  # the scheme sliced off below is ASCII `https://`, never a folded one
    authority = re.split(r"[/?#]", str(value)[len("https://") :], maxsplit=1)[0]
    host = repository_url.split("://", 1)[-1].split("/", 1)[0]
    if not host or not authority.isascii() or not host.isascii():
        return None
    return str(value) if authority.lower() == host.lower() else None


def _integer(value: Any) -> TypeGuard[int]:
    """A positive whole JSON number, as GitLab's iids and ids are; `true` and `false`, zero
    and negative numbers are none."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def gitlab_reader(
    scope: Scope, engine: Engine, project_id: str, key: bytes | None
) -> tuple[Any, Any] | None:
    """The worker that queues this GitLab project's reads and the project's row as read for
    the grant, or None while the hub holds no grant for it (§17.4.1: such a delivery is
    `202` and writes nothing, whatever its body). The grant is the
    project's token store's own decision (`forge_project_tokens.grant`): a token for the
    current URL, set by the human `confirmed_by` names while the repository is confirmed,
    that the instance key opens and GitLab has not refused. The token itself is not kept
    here: the read that uses it asks for it again."""
    worker = getattr(getattr(scope.get("app"), "state", None), "probe", None)
    if worker is None:
        return None
    with engine.connect() as conn:
        # The project as it is now, not the row read before the body: a confirmation cleared
        # meanwhile (an organisation owner's demotion, §6.26) grants nothing.
        current = conn.execute(select(t.project).where(t.project.c.id == project_id)).first()
        if current is None:
            return None
        try:
            forge_project_tokens.grant(conn, key, current)
        except forge_project_tokens.NoGrant:
            return None
    # Admission only: the reads these jobs start (`probe.observe_report`, `announce_merges`,
    # `announce_deploy`) ask `forge_project_tokens.grant` again before every GitLab call.
    return worker, current


def _new_commits(attributes: dict[str, Any]) -> bool:
    """An `update` that pushed commits: GitLab names the previous head as `oldrev` then."""
    oldrev = attributes.get("oldrev")
    return isinstance(oldrev, str) and bool(oldrev.strip())


def _dispatch_gitlab(
    scope: Scope, engine: Engine, key: bytes | None, project: Any, body: bytes
) -> str:
    """§17.4.1's event table: queue the reads a GitLab delivery asks for; `ok`, `ignored`,
    or `invalid` for a body that is not a JSON object. Without a grant the delivery is
    ignored before its body is parsed; with one, every later step reads the project as the
    grant found it."""
    granted = gitlab_reader(scope, engine, project.id, key)
    if granted is None:
        return "ignored"
    worker, project = granted
    payload = _payload(body)
    if payload is None:
        return "invalid"
    event = _header(scope, b"x-gitlab-event")
    kind = GITLAB_EVENTS.get(event or "")
    if kind is None or payload.get("object_kind") != kind:
        return "ignored"
    # Fail closed: a group webhook sharing the secret names its own projects.
    if not same_repository(_object(payload, "project").get("web_url"), project.repository_url):
        return "ignored"
    delivery = delivery_id(scope, b"x-gitlab-event-uuid")
    enabled = ticker.settings(project)["enabled"]
    if kind == "deployment":
        deployment_id = payload.get("deployment_id")
        if not enabled or payload.get("status") != "success" or not _integer(deployment_id):
            return "ignored"
        worker.deploy_now(project.id, deployment_id, delivery)
        return "ok"
    attributes = _object(payload, "object_attributes")
    iid, action = attributes.get("iid"), attributes.get("action")
    merge = action == "merge"
    pushed = action == "update" and _new_commits(attributes)
    if not _integer(iid) or not (merge or pushed or action == "close"):
        return "ignored"
    with engine.connect() as conn:
        named = [card.id for card in cards.naming_pr(conn, project.id, iid)]
    announce = merge and enabled
    if not announce and not named:
        return "ignored"  # nothing is read
    if announce:
        worker.merges_now(project.id, delivery, iid)
    for card_id in named:
        worker.report_stored(card_id)  # the card's report is read again (§6.6)
    return "ok"


def _record(engine: Engine, project_id: str, result: str) -> None:
    """The last verified delivery, shown on the webhook (§17.4); never an event."""
    with engine.begin() as conn:
        conn.execute(
            update(t.forge_webhook)
            .where(t.forge_webhook.c.project_id == project_id)
            .values(last_delivery_at=clock.now(), last_result=result)
        )


# --- the admin's side: the view, creating, rotating and removing the secret ------------


def url(public_url: str, full_name: str) -> str:
    return f"{public_url}/api/v1/projects/{full_name}/forge/webhook"


def view(conn: Connection, project: Any, public_url: str, key: bytes | None) -> dict[str, Any]:
    """`configured` only for a secret the instance key opens: one it cannot open counts
    as not set, as §16.2 has it for the SMTP password, and verifies no delivery."""
    hook = conn.execute(
        select(t.forge_webhook).where(t.forge_webhook.c.project_id == project.id)
    ).first()
    return {
        "configured": hook is not None and _opens(key, project.id, hook.secret_sealed),
        "url": url(public_url, namespace.full_name(conn, project)),
        "created_at": clock.rfc3339(hook.created_at) if hook else None,
        "rotated_at": clock.rfc3339(hook.rotated_at) if hook and hook.rotated_at else None,
        "last_delivery_at": (
            clock.rfc3339(hook.last_delivery_at) if hook and hook.last_delivery_at else None
        ),
        "last_result": hook.last_result if hook else None,
    }


def _opens(key: bytes | None, project_id: str, sealed: bytes) -> bool:
    if key is None:
        return False
    try:
        secretbox.open_either(key, field(project_id), sealed)
    except secretbox.SealedError:
        return False
    return True


def check_secrets(engine: Engine, key: bytes | None) -> int:
    """At startup: how many stored webhook secrets the instance key does not open, logged
    loud once; those hooks refuse every delivery until their secret is rotated."""
    with engine.connect() as conn:
        rows = conn.execute(
            select(t.project.c.id, t.project.c.slug, t.forge_webhook.c.secret_sealed).join(
                t.project, t.project.c.id == t.forge_webhook.c.project_id
            )
        ).all()
    unusable = sorted(row.slug for row in rows if not _opens(key, row.id, row.secret_sealed))
    if unusable:
        log.error(
            "%d forge webhook secret(s) cannot be opened (%s): MAITY_SECRET_KEY is %s; "
            "their deliveries are refused until the secret is rotated",
            len(unusable),
            ", ".join(unusable),
            "unset" if key is None else "not the key they were sealed with",
        )
    return len(unusable)


def rotate(conn: Connection, project: Any, key: bytes | None, actor: events.Actor, by: str) -> str:
    """Create or rotate the secret; the previous one stops working at once. Returns the
    new secret, which no other answer ever shows again."""
    if key is None:
        raise ApiError(409, "secret_key_missing", "the instance has no MAITY_SECRET_KEY")
    events.lock_project(conn, project.id)
    secret = secrets.token_urlsafe(32)
    sealed = secretbox.seal(key, field(project.id), secret.encode())
    now = clock.now()
    exists = conn.execute(
        select(t.forge_webhook.c.project_id).where(t.forge_webhook.c.project_id == project.id)
    ).first()
    if exists:
        conn.execute(
            update(t.forge_webhook)
            .where(t.forge_webhook.c.project_id == project.id)
            .values(secret_sealed=sealed, rotated_at=now)
        )
    else:
        conn.execute(
            insert(t.forge_webhook).values(
                project_id=project.id, secret_sealed=sealed, created_at=now
            )
        )
    _changed(conn, project.id, "rotated" if exists else "created", actor, by)
    return secret


def remove(conn: Connection, project: Any, actor: events.Actor, by: str) -> None:
    events.lock_project(conn, project.id)
    gone = conn.execute(
        delete(t.forge_webhook).where(t.forge_webhook.c.project_id == project.id)
    ).rowcount
    if gone:
        _changed(conn, project.id, "removed", actor, by)


def _changed(conn: Connection, project_id: str, action: str, actor: events.Actor, by: str) -> None:
    """`forge_webhook_changed` to the owners and admins; never the secret (§17.12)."""
    events.emit(
        conn,
        project_id,
        "forge_webhook_changed",
        ["trust:owner", "trust:admin"],
        {"action": action, "by": by},
        actor=actor,
    )
