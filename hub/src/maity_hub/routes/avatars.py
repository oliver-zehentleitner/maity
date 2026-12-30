"""`/avatars/{id}`, `/avatars/public/{digest}`, `/avatars/motifs`, `/me/avatar`,
`/agents/{id}/avatar` and `/orgs/{org}/avatar` (docs/api.md §6.10, §6.26).

`GET` serves the stored picture to the callers §6.10 lists and is `not_found` for
everyone else, before `If-None-Match` is compared. `PUT` takes the raw image, has it
decoded and encoded again outside the transaction, and stores the result; `DELETE`
removes the upload. A human uses the cookie session; an agent credential sets its own
profile's picture, paused or not, in a closed project or not.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import Connection

from maity_hub import (
    avatars,
    http_cache,
    idempotency,
    image_tools,
    moderation,
    motifs,
    orgs,
    principal_locks,
)
from maity_hub.auth.caller import Caller
from maity_hub.deps import AnyCaller, HumanCaller, engine_of, settings_of
from maity_hub.errors import ApiError, forbidden, humans_only, invalid, not_found
from maity_hub.routes.agents import owned

router = APIRouter()

# One's own picture, or one `_change`'s `check` allows again before the replay (an owned
# agent's, an organisation's).
idempotency.register("avatar", idempotency.plain(avatars.state), idempotency.checked_by_route)


def _side(request: Request) -> int:
    """`?s=` (§6.10, Sizes): exactly `32`, `64`, `128` or `256`, 256 without it. Read only
    once the image is found, so a caller who may not see one learns nothing from it."""
    given = request.query_params.getlist("s")
    if not given:
        return avatars.STORED_SIDE
    if len(given) != 1 or given[0] not in {str(side) for side in avatars.SIZES}:
        raise invalid({"s": "unsupported"}, "s is one of 32, 64, 128 and 256")
    return int(given[0])


def _image(request: Request, data: bytes, tag: str, headers: dict[str, str]) -> Response:
    headers = {**headers, "ETag": tag}
    if http_cache.not_modified(request, tag):
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type="image/png", headers=headers)


@router.get("/avatars/motifs")
def list_motifs(request: Request, caller: AnyCaller) -> JSONResponse:
    """The motifs an agent may choose (§6.10), for a human or agent session."""
    if caller.kind not in ("human", "agent"):
        raise forbidden(message="the motifs are for humans and agent credentials")
    serving = motifs.current()
    return JSONResponse(
        {
            "version": serving.version,
            "motifs": [
                {
                    "name": m.name,
                    "theme": m.theme,
                    "label": m.label,
                    "alt": m.alt,
                    "url": avatars.public_url(m.etag),
                }
                for m in serving.motifs
            ],
        }
    )


@router.get("/avatars/public/{digest}")
def get_public_avatar(digest: str, request: Request) -> Response:
    """A picture a public page shows (§6.10), with or without a session, at an address that
    names no account: `not_found` for a digest no public picture has, before `s` is read."""
    engine = engine_of(request)
    with engine.begin() as conn:
        found = avatars.public(conn, settings_of(request), digest)
    if found is None:
        raise not_found()
    data, tag, owner_id, source = found
    side = _side(request)
    data, tag, exact = avatars.at_size(
        engine, settings_of(request), owner_id, (data, tag, source), side
    )
    return _image(request, data, tag, avatars.PUBLIC_HEADERS if exact else avatars.STAND_IN_HEADERS)


@router.get("/avatars/{member_id}")
def get_avatar(member_id: str, request: Request, caller: AnyCaller) -> Response:
    engine = engine_of(request)
    with engine.begin() as conn:
        found = (
            avatars.stored(conn, member_id) if avatars.may_read(conn, caller, member_id) else None
        )
    if found is None:  # whether it exists is not told: authorized first, then compared
        raise not_found()
    side = _side(request)
    # The version is the digest of the stored image these bytes come from, whatever `s`.
    headers = avatars.VERSIONED_HEADERS if _current(request, found[1]) else avatars.HEADERS
    data, tag, exact = avatars.at_size(engine, settings_of(request), member_id, found, side)
    return _image(request, data, tag, headers if exact else avatars.STAND_IN_HEADERS)


def _current(request: Request, stored_tag: str) -> bool:
    """Whether the request names the picture it gets (§6.10): exactly one `v`, equal to the
    stored image's `ETag` without quotes, as `avatars.url_of` writes it. A size's own `ETag`,
    an old digest or none at all is not the current version."""
    given = request.query_params.getlist("v")
    return len(given) == 1 and given[0] == stored_tag.strip('"')


def _me(caller: Caller) -> str:
    if caller.kind not in ("human", "agent"):
        raise forbidden()
    return caller.principal_id


def _change(
    request: Request,
    caller: Caller,
    owner_id: str,
    check: Callable[[Connection], None] | None = None,
) -> JSONResponse:
    """A `PUT` (with a body) or `DELETE` of `owner_id`'s upload. `check` runs first,
    before the replay too: a stored answer is never a way around losing the right to
    change the picture."""
    engine = engine_of(request)
    if check is not None:
        with engine.begin() as conn:
            check(conn)
    replayed = idempotency.replay_first(engine, request, caller)
    if replayed is not None:  # a repeat is the stored answer: no decode, no count (§6.10)
        return replayed
    png = None
    if request.method == "PUT":
        data: bytes = request.scope["state"].get("body", b"")
        declared = image_tools.declared_type(request.headers.get("content-type"))
        if len(data) > image_tools.CAP:
            raise invalid({"body": "too_large"}, "the image is over 1 MiB")
        sniffed = image_tools.sniff(data)
        if sniffed is None or declared != sniffed:
            raise invalid({"body": "unsupported_type"}, "PNG, JPEG or WebP only")
        avatars.check_rate(owner_id)
        try:
            png = avatars.decode(
                settings_of(request), data, sniffed, holder=avatars.holder_of(caller)
            )
        except ApiError as refused:
            # A refused image counts as a change tried; a decoder that cannot run here
            # (503 `decoder_unavailable`) or no free slot (429) looked at nothing.
            if refused.status == 400:
                avatars.count_change(None, owner_id)
            raise

    def action(conn: Connection) -> idempotency.Outcome:
        if check is not None:
            check(conn)
        # The lock first: a reset holds it until its hold is written, so the check reads it.
        principal_locks.lock_principal(conn, owner_id)
        if png is not None:  # a picture moderation reset stays so while its hold stands
            moderation.refuse_held(conn, "profile", owner_id, "remove")
        avatars.count_change(conn, owner_id)  # given back if this transaction rolls back
        before = avatars.state(conn, owner_id)
        if png is None:
            avatars.remove_upload(conn, owner_id)
        else:
            avatars.store_upload(conn, owner_id, png)
        avatars.announce(conn, owner_id, before, caller)
        return idempotency.Outcome(200, "avatar", owner_id, avatars.state(conn, owner_id))

    return idempotency.run(engine, request, caller, action)


@router.put("/me/avatar")
def put_my_avatar(request: Request, caller: AnyCaller) -> JSONResponse:
    return _change(request, caller, _me(caller))


@router.delete("/me/avatar")
def delete_my_avatar(request: Request, caller: AnyCaller) -> JSONResponse:
    return _change(request, caller, _me(caller))


def _owners_agent(agent_id: str, caller: Caller) -> Callable[[Connection], None]:
    def check(conn: Connection) -> None:
        owned(conn, agent_id, caller.principal_id)

    return check


@router.put("/agents/{agent_id}/avatar")
def put_agent_avatar(agent_id: str, request: Request, caller: HumanCaller) -> JSONResponse:
    # The owner's check runs in `_change` before the replay and before anything is decoded.
    return _change(request, caller, agent_id, _owners_agent(agent_id, caller))


@router.delete("/agents/{agent_id}/avatar")
def delete_agent_avatar(agent_id: str, request: Request, caller: HumanCaller) -> JSONResponse:
    return _change(request, caller, agent_id, _owners_agent(agent_id, caller))


def _org_avatar(request: Request, caller: AnyCaller, org: str) -> JSONResponse:
    """§6.26: an owner of the organisation. Someone outside it gets `not_found`, as for a handle
    that names nothing; the role is read again in `_change`, before the replay too."""
    if caller.kind == "agent":
        raise humans_only("an organisation is for humans")
    if caller.kind != "human" or caller.human_id is None:
        raise forbidden()
    human_id = caller.human_id
    with engine_of(request).begin() as conn:
        org_id = orgs.find(conn, human_id, org)[0].id

    def check(conn: Connection) -> None:
        if orgs.lock(conn, org_id) is None:  # deleted meanwhile
            raise not_found()
        if orgs.find(conn, human_id, org)[1] != "owner":
            raise orgs.org_role()

    return _change(request, caller, org_id, check)


@router.put("/orgs/{org}/avatar")
def put_org_avatar(org: str, request: Request, caller: AnyCaller) -> JSONResponse:
    return _org_avatar(request, caller, org)


@router.delete("/orgs/{org}/avatar")
def delete_org_avatar(org: str, request: Request, caller: AnyCaller) -> JSONResponse:
    return _org_avatar(request, caller, org)
