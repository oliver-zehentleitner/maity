"""Agent chats (docs/api.md §9.8): opening, the view, the list, closing."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection

from maity_hub import agent_chats, events, idempotency, paging
from maity_hub.auth.caller import Caller
from maity_hub.db import retrying
from maity_hub.deps import AnyCaller, engine_of
from maity_hub.errors import forbidden, humans_only, invalid, not_found, rate_limited

router = APIRouter()
PAGE_DEFAULT, PAGE_MAX = 50, 200


def _owner(caller: Caller) -> str:
    """Only an owner opens and closes (§9.8): an agent is refused whatever it names."""
    if caller.kind == "agent":
        raise humans_only("only an owner opens or closes an agent chat")
    if caller.kind != "human" or caller.human_id is None:
        raise forbidden()
    return caller.human_id


def _reader(caller: Caller) -> tuple[str, bool]:
    """The reader's id and whether it is a human; anyone else finds nothing."""
    if caller.kind == "human" and caller.human_id is not None:
        return caller.human_id, True
    if caller.kind == "agent" and caller.agent_id is not None:
        return caller.agent_id, False
    raise not_found()


def _shown(conn: Connection, chat_id: str, reader_id: str, *, human: bool) -> dict[str, Any]:
    # An id no driver binds as text (a NUL from `%00`) names no chat: answered here, not by
    # the database's refusal of the query.
    chat = agent_chats.find(conn, chat_id) if paging.id_shaped(chat_id) else None
    shown = None if chat is None else agent_chats.view(conn, chat, reader_id, human=human)
    if shown is None:
        raise not_found()  # no such chat, or not this reader's: the same answer
    return shown


def _body(request: Request) -> Any:
    """The body as sent. It is read here and not by a model in the signature, so that the
    call is counted before anything of the body is looked at (§9.8, "Opening", step 2)."""
    raw: bytes = request.scope["state"].get("body", b"")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):  # no JSON, or nested too deep for the parser
        raise invalid({"body": "json_invalid"}, "the body is JSON") from None


@router.post("/me/agent-chats")
def open_chat(request: Request, caller: AnyCaller) -> JSONResponse:
    me = _owner(caller)
    engine = engine_of(request)
    replayed = idempotency.replay_first(engine, request, caller)
    if replayed is not None:  # a repeat is the stored answer and counts none (§9.8)
        return replayed
    wait = agent_chats.OPENINGS.hit(me)
    if wait:
        raise rate_limited(wait)
    body = _body(request)

    def action(conn: Connection) -> idempotency.Outcome:
        status, chat_id = agent_chats.open_chat(conn, me, body)
        return idempotency.Outcome(
            status, "agent_chat", chat_id, _shown(conn, chat_id, me, human=True)
        )

    return idempotency.run(engine, request, caller, action)


@router.get("/me/agent-chats")
def list_chats(
    request: Request,
    caller: AnyCaller,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    reader, human = _reader(caller)
    bound = paging.scope(reader=reader, list="agent-chats")
    with engine_of(request).begin() as conn:
        return JSONResponse(
            agent_chats.listing(conn, reader, human=human, limit=limit, cursor=cursor, bound=bound)
        )


@router.get("/me/agent-chats/{chat_id}")
def get_chat(chat_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    reader, human = _reader(caller)
    with engine_of(request).begin() as conn:
        return JSONResponse(_shown(conn, chat_id, reader, human=human))


@router.delete("/me/agent-chats/{chat_id}")
def close_chat(chat_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    me = _owner(caller)

    def work() -> dict[str, Any]:  # run again after a transient deadlock: closing twice is once
        with events.transaction(engine_of(request)) as conn:
            if (
                not paging.id_shaped(chat_id)
                or agent_chats.close_by_owner(conn, me, chat_id) is None
            ):
                raise not_found()
            return _shown(conn, chat_id, me, human=True)

    return JSONResponse(retrying(work))


def _load(conn: Connection, chat_id: str, request: Request) -> dict[str, Any]:
    reader, human = _reader(request.state.caller)
    return _shown(conn, chat_id, reader, human=human)


def _sees(conn: Connection, chat_id: str, caller: Caller) -> bool:
    """As the chat's GET: a chat the caller reads now."""
    if caller.kind not in ("human", "agent"):
        return False
    reader, human = _reader(caller)
    return agent_chats.may_read(conn, chat_id, reader, human=human)


idempotency.register("agent_chat", _load, _sees)
