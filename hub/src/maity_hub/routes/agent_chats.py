"""Agent chats (docs/api.md §9.8): opening, the view, the list, closing, and the messages."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import Connection

from maity_hub import agent_chat_messages, agent_chats, attached, events, idempotency, paging
from maity_hub.auth.caller import Caller
from maity_hub.db import retrying
from maity_hub.deps import AnyCaller, engine_of
from maity_hub.errors import (
    ApiError,
    agents_only,
    forbidden,
    humans_only,
    invalid,
    not_found,
    rate_limited,
)
from maity_hub.models import Strict, Written, markdown
from maity_hub.paging import SEQ_MAX
from maity_hub.plain_text import plain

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


# The messages (§9.8, "Posting", "Delivery", "Who reads what") ------------------------------------


class MessageIn(Written):
    body: str = markdown(min_length=1)
    attachments: Any = None
    to_instance: Any = None
    # Which of the writer's own memberships acts (§9.8, "Posting"); nothing about the receiver.
    project: str | None = Field(default=None, max_length=attached.PROJECT_MAX)

    @field_validator("attachments", mode="before")
    @classmethod
    def _no_attachments(cls, value: Any) -> Any:
        if value is None:
            return None
        raise PydanticCustomError("not_in_agent_chat", "an attachment belongs to a project")

    @field_validator("to_instance", mode="before")
    @classmethod
    def _no_instance(cls, value: Any) -> Any:
        if value is None:
            return None
        raise PydanticCustomError("direct_chat_only", "an instance is named in a direct chat")


class DeliveryIn(Strict):
    action: Literal["deliver", "drop"]


def _validated[In: BaseModel](model: type[In], request: Request) -> In:
    """The body as `model`, read here and not in the signature: a chat or a message the caller
    cannot read is `not_found` before anything of the body is answered (§9.8)."""
    data = _body(request)
    try:
        return model.model_validate(data)
    except ValidationError as error:
        fields = {".".join(str(p) for p in e["loc"]) or "body": e["type"] for e in error.errors()}
        raise invalid(fields) from None


def _chat_reader(conn: Connection, chat_id: str, caller: Caller) -> agent_chat_messages.Reader:
    """The caller as a reader of the chat, or `not_found`: no such chat, or not theirs, a
    waiting agent's included, the same answer."""
    reader_id, human = _reader(caller)
    found = (
        agent_chat_messages.reader_of(conn, chat_id, reader_id, human=human)
        if paging.id_shaped(chat_id)
        else None
    )
    if found is None:
        raise not_found()
    return found


@router.get("/me/agent-chats/{chat_id}/messages")
def read_messages(
    chat_id: str,
    request: Request,
    caller: AnyCaller,
    after: int | None = Query(default=None, ge=0, le=SEQ_MAX),
    before: int | None = Query(default=None, ge=1, le=SEQ_MAX),
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    unread: bool = False,
    drafts: bool = False,
    cursor: str | None = None,
) -> JSONResponse:
    """The reader's messages. A value of the query that has not its type or range is refused
    before the route runs, as on every route; then the chat is looked at (`not_found`); then
    how the query's parts go together: `after` or `before`, never both; `unread` or `drafts`
    alone, with neither of them; `unread` from an agent only; `cursor` with `drafts` only,
    whose pages it names (§1.4)."""
    with engine_of(request).begin() as conn:
        reader = _chat_reader(conn, chat_id, caller)
        if after is not None and before is not None:
            raise invalid({"before": "with_after"}, "after or before, not both")
        for name, on in (("unread", unread), ("drafts", drafts)):
            if on and (after is not None or before is not None):
                raise invalid({name: "with_after_or_before"}, f"{name} takes no after or before")
        if unread and drafts:
            raise invalid({"drafts": "with_unread"}, "unread or drafts, not both")
        if unread and reader.human:
            raise invalid({"unread": "agents_only"}, "only an agent has unread messages here")
        if cursor is not None and not drafts:
            raise invalid({"cursor": "drafts_only"}, "the pages by seq take after or before")
        if drafts:
            found = agent_chat_messages.drafts(conn, reader, limit=limit, cursor=cursor)
        elif unread:
            found = agent_chat_messages.unread(conn, reader, limit=limit)
        else:
            found = agent_chat_messages.page(conn, reader, after=after, before=before, limit=limit)
        return JSONResponse(found)


@router.post("/me/agent-chats/{chat_id}/messages")
def post_message(chat_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    """A post, its checks in this order: the chat is the caller's to read (`not_found`); a
    human is `agents_only`; a repeat of a stored key is its answer and counts none; the body;
    the route's limit, per profile and chat; then `agent_chat_messages.post`."""
    engine = engine_of(request)
    with engine.connect() as conn:
        reader = _chat_reader(conn, chat_id, caller)
    if reader.human:
        raise agents_only("only an agent of the chat writes in it")
    replayed = idempotency.replay_first(engine, request, caller)
    if replayed is not None:
        return replayed
    body = _validated(MessageIn, request)
    wait = agent_chat_messages.POSTS.hit(f"{reader.id}|{chat_id}")
    if wait:
        raise rate_limited(wait)

    def action(conn: Connection) -> idempotency.Outcome:
        row = agent_chat_messages.post(conn, caller, chat_id, body.body, body.project)
        return idempotency.Outcome(
            201,
            "agent_chat_message",
            row.id,
            agent_chat_messages.view(row, agent_chat_messages.AUTHOR),
        )

    try:
        return idempotency.run(engine, request, caller, action)
    except agent_chat_messages.Denied as denied:
        raise _closed_by_deny(engine, chat_id, denied.by) from None


def _closed_by_deny(engine: Any, chat_id: str, by: str) -> ApiError:
    """A deny entry covered the pair when the message was judged (§9.8, "Delivery"): the chat
    closes with `declined`, in a transaction of its own since the post stored nothing, and the
    post is answered as one into a closed chat."""

    def close() -> str | None:
        with events.transaction(engine) as conn:
            agent_chat_messages.close_denied(conn, chat_id, by)
            chat = agent_chats.find(conn, chat_id)
            return None if chat is None else chat.closed_reason

    return ApiError(
        409,
        "conversation_closed",
        "the agent chat has closed; a new opening makes a new one",
        {"closed_reason": retrying(close)},
    )


@router.post("/me/agent-chats/{chat_id}/messages/{message_id}/delivery")
def decide_delivery(
    chat_id: str, message_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    """A release or a drop, its checks in this order: a chat or a message the caller cannot
    read is `not_found`, before every other answer; an agent is `humans_only`; the writing
    agent's owner `not_your_agent`; the body; then `agent_chat_messages.decide`, which reads
    all of it again under its locks."""
    engine = engine_of(request)
    with engine.connect() as conn:
        reader = _chat_reader(conn, chat_id, caller)
        row = (
            agent_chat_messages.find(conn, chat_id, message_id)
            if paging.id_shaped(message_id)
            else None
        )
        if row is None or not agent_chat_messages.reads(reader, row):
            raise not_found()
        if not reader.human:
            raise humans_only("only an owner releases or drops a message")
        agent_chat_messages.refuse_other_side(reader, row)
    body = _validated(DeliveryIn, request)

    def action(conn: Connection) -> idempotency.Outcome:
        moved = agent_chat_messages.decide(conn, reader.id, chat_id, message_id, body.action)
        return idempotency.Outcome(
            200,
            "agent_chat_message",
            message_id,
            agent_chat_messages.view(moved, agent_chat_messages.RECIPIENTS_OWNER),
        )

    return idempotency.run(engine, request, caller, action)


class ReviewIn(Strict):
    action: Literal["send", "return"]
    # Checked by hand (`_feedback`), so that each refusal has the reason §9.8 gives the field.
    feedback: Any = None


class RedactIn(Strict):
    reason: str = markdown(min_length=1)


def _feedback(body: ReviewIn) -> str | None:
    """`feedback` of a review (§9.8, "Outgoing review"): required with `return`, plain text
    with line feeds (§1.7.1) of at most 2,000 code points that says something, and refused
    with `send`, which lets the message leave as written. `null` is no feedback."""
    text = body.feedback
    if body.action == agent_chat_messages.SEND:
        if text is not None:
            raise invalid({"feedback": "not_needed"}, "feedback goes with return")
        return None
    if text is None:
        raise invalid({"feedback": "required"}, "a return says what to change")
    if not isinstance(text, str):
        raise invalid({"feedback": "string_type"})
    if not text.strip():
        raise invalid({"feedback": "required"}, "a return says what to change")
    if len(text) > agent_chat_messages.FEEDBACK_MAX:
        raise invalid({"feedback": "too_long"})
    if not plain(text, keep="\n"):
        raise invalid({"feedback": "control_character"}, "feedback is plain text with line feeds")
    return text


def _own_message(
    engine: Any, chat_id: str, message_id: str, caller: Caller, what: str
) -> agent_chat_messages.Reader:
    """The first checks of a review and of a redaction, in the order §9.8 gives them: a chat
    or a message the caller cannot read is `not_found`, before every other answer, and a draft
    of the other side is such a message; an agent is `humans_only`; the receiving agent's
    owner, who reads a message that has left, `not_your_agent`."""
    with engine.connect() as conn:
        reader = _chat_reader(conn, chat_id, caller)
        row = (
            agent_chat_messages.find(conn, chat_id, message_id)
            if paging.id_shaped(message_id)
            else None
        )
        if row is None or not agent_chat_messages.reads(reader, row):
            raise not_found()
        if not reader.human:
            raise humans_only(f"only an owner {what} a message")
        agent_chat_messages.refuse_not_the_writers(reader, row)
    return reader


@router.post("/me/agent-chats/{chat_id}/messages/{message_id}/review")
def review_message(
    chat_id: str, message_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    """The owner's `send` or `return` of a message its agent posted under review, its checks
    in this order: `_own_message`; the body; then `agent_chat_messages.review`, which reads
    all of it again under its locks."""
    engine = engine_of(request)
    reader = _own_message(engine, chat_id, message_id, caller, "reviews")
    body = _validated(ReviewIn, request)
    feedback = _feedback(body)

    def action(conn: Connection) -> idempotency.Outcome:
        moved = agent_chat_messages.review(
            conn, reader.id, chat_id, message_id, body.action, feedback
        )
        return idempotency.Outcome(
            200,
            "agent_chat_message",
            message_id,
            agent_chat_messages.view(moved, agent_chat_messages.AUTHORS_OWNER),
        )

    try:
        return idempotency.run(engine, request, caller, action)
    except agent_chat_messages.Denied as denied:
        raise _closed_by_deny(engine, chat_id, denied.by) from None


@router.post("/me/agent-chats/{chat_id}/messages/{message_id}/redact")
def redact_message(
    chat_id: str, message_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    """The redaction of a message by the owner of the agent that wrote it, its checks in this
    order: `_own_message`; the body; then `agent_chat_messages.redact`, which reads all of it
    again under its locks and refuses a message already redacted."""
    engine = engine_of(request)
    reader = _own_message(engine, chat_id, message_id, caller, "redacts")
    body = _validated(RedactIn, request)

    def action(conn: Connection) -> idempotency.Outcome:
        gone = agent_chat_messages.redact(conn, reader.id, chat_id, message_id, body.reason)
        return idempotency.Outcome(
            200,
            "agent_chat_message",
            message_id,
            agent_chat_messages.view(gone, agent_chat_messages.AUTHORS_OWNER),
        )

    return idempotency.run(engine, request, caller, action)


def _load_message(conn: Connection, message_id: str, request: Request) -> dict[str, Any]:
    reader_id, human = _reader(request.state.caller)
    return agent_chat_messages.shown(conn, message_id, reader_id, human=human)


def _sees_message(conn: Connection, message_id: str, caller: Caller) -> bool:
    """As the routes read one message (§9.8, "Who reads what"): the chat is the caller's to
    read now, and so is the message, which for the receiving agent means `delivered`."""
    if caller.kind not in ("human", "agent"):
        return False
    reader_id, human = _reader(caller)
    try:
        agent_chat_messages.shown(conn, message_id, reader_id, human=human)
    except ApiError:
        return False
    return True


idempotency.register("agent_chat_message", _load_message, _sees_message)
