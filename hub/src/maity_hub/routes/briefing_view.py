"""What an agent is told (docs/api.md §19.3.1): the parts of the resume packet that say who it is
and how to work, as a resume of that membership would compute them now.

The view grants no right of its own: a part the caller may not read where it is served is its
outline, without the text. Reading opens no session, emits nothing and moves no cursor.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection, select

from maity_hub import (
    avatars,
    bridges,
    briefing_layers,
    clock,
    instances,
    memory,
    namespace,
    onboarding,
    preferences,
    rules,
    subagents,
    told,
)
from maity_hub import tables as t
from maity_hub.access import Membership, member_row_or_none, membership, membership_or_none
from maity_hub.auth.caller import Caller
from maity_hub.deps import AnyCaller, engine_of, settings_of
from maity_hub.errors import forbidden, humans_only, invalid, not_found
from maity_hub.member_views import paused
from maity_hub.namespace import ProjectRoute

router = APIRouter(route_class=ProjectRoute)

KEEP_THE_WHY = ("skill", "config", "personal_defaults", "enabled")
COMMITMENT = ("commitment", "acknowledged_at", "acknowledge_by", "ack")
SOUL_OUTLINE = ("version", "by", "confirmed_by", "updated_at")
# Never "all but the text": `proposed_by` can name a project the reader is no member of.
PREFERENCES_OUTLINE = ("human", *SOUL_OUTLINE)


def _outline(text: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if text is None else {k: text[k] for k in PREFERENCES_OUTLINE if k in text}


def _preferences(block: dict[str, Any], caller: Caller) -> dict[str, Any]:
    """A human's text only for that human (§19.4)."""
    return {
        **block,
        "items": [
            item if item["human"]["id"] == caller.human_id else _outline(item)
            for item in block["items"]
        ],
    }


def _memory(
    conn: Connection,
    viewed: Membership,
    agent_id: str,
    reader: Membership,
    owns: bool,
    member_parts: bool,
) -> dict[str, Any]:
    """The compact view the packet carries (an agent from outside: its soul alone), each store
    only for a caller who reads it (§19.1, §19.2)."""
    compact = memory.compact_block if member_parts else memory.outside_compact_block
    block = compact(conn, viewed, agent_id)
    soul = block["soul"]
    if not owns:
        block["soul"] = {key: soul[key] for key in SOUL_OUTLINE}
    readers = {
        "team": memory.reads_team(conn, reader, viewed.row),
        "role": memory.reads_role(reader, viewed.role),
        "community": reader.may("project:read"),
    }
    for store, reads in readers.items():
        if not reads:
            block[store] = {
                **({"role": viewed.role} if store == "role" else {}),
                "total": block[store]["total"],
            }
    return block


def _me(conn: Connection, agent: Any, owner: Any, credential: Any) -> dict[str, Any]:
    me = {
        **told.me_block(agent, owner),  # §6.3
        "avatar_url": avatars.urls(conn, [agent.id])[agent.id],
        "owner": {"id": owner.id, "handle": owner.handle},
    }
    if credential is not None:
        me |= {
            "instance": credential.instance,
            "address": instances.address(agent.id, credential.instance),
            "dormant": instances.dormant_view(credential),
        }
    return me


def _credential(conn: Connection, membership_id: int, instance: str | None) -> Any:
    if instance is None:
        return None
    found = conn.execute(
        instances.credential_rows().where(
            t.instance_attachment.c.membership_id == membership_id,
            t.credential.c.instance == instance,
            instances.attached_now(),
        )
    ).first()
    if found is None:
        raise invalid({"instance": "not_an_instance"})
    return found


def _supervised(conn: Connection, membership_id: int, credential: Any) -> bool:
    """Whether a resume of this instance would come from a session a runner supervises
    (§15.11), as the runner decides it: it sends the supervisor only for a placement that is
    not `interactive` (cli runner/adapters.py, `headless`). Only the instance viewed counts, a
    sibling's placement never; without `?instance=` the view names no instance, so no runner
    session, and gets the duty of a session that waits for itself."""
    if credential is None:
        return False
    placed = conn.execute(
        select(t.placement.c.id).where(
            t.placement.c.membership_id == membership_id,
            t.placement.c.credential_id == credential.id,
            t.placement.c.active.is_(True),
            t.placement.c.mode != "interactive",
        )
    ).first()
    return placed is not None


def _view(
    conn: Connection,
    project: Any,
    target: Any,
    caller: Caller,
    reader: Membership | None,
    credential: Any,
    settings: Any,
) -> dict[str, Any]:
    viewed = Membership(project, target, "agent")
    agent = conn.execute(
        select(t.agent_profile).where(t.agent_profile.c.id == target.agent_id)
    ).one()
    owner = conn.execute(select(t.human).where(t.human.c.id == agent.owner_id)).one()
    owns = owner.id == caller.human_id
    head = {
        "generated_at": clock.rfc3339(clock.now()),
        "me": _me(conn, agent, owner, credential),
    }
    if target.isolated_since is not None:  # the small packet it would get (§6.2)
        return {**head, **told.isolated_packet(viewed, namespace.full_name(conn, project))}
    texts, given = preferences.texts(conn, viewed)
    bridging_for = bridges.views(conn, [viewed.id])[viewed.id]["bridging_for"]
    # The resume's own assembly and rendering (§6.28), so the two cannot drift. The target's own
    # rule: an agent from outside gets none of the project's briefings in its packet, so the
    # view shows its owner none either (§19.3.1: no right of its own).
    built, shown = told.briefing_block(
        conn, project, viewed, bridging=bool(bridging_for), view=True
    )
    outside = {
        # Another owner's agent's own owner's text is that owner's alone (§19.3.1).
        "briefing": shown if owns else briefing_layers.hide_foreign_global(shown),
        "discuss_first": built.discuss_first,
        "owner_preferences": given if owns else _outline(given),
        # The owner's instruction as the resume packet carries it (§5.2, §19.3.1).
        "subagents": subagents.block(conn, target),
        "team": instances.team(conn, target),
        "paused": paused(target) or (credential and instances.paused_view(credential)) or None,
    }
    if reader is None:  # what §6.2 lets an owner outside read of the agent
        return {**head, "membership": outside}
    supervised = _supervised(conn, viewed.id, credential)
    check_in = None
    rules_block: dict[str, Any] = {"version": project.rules_version}
    project_parts: dict[str, Any] = {}
    # An agent with trust `outside` gets no onboarding, no rules text, no setup, no Keep the
    # Why, no human's preferences and its soul alone of the memory at resume (§2.3 "Outside"),
    # so its view shows the same: the resume's own decision and builders.
    member_parts = told.member_parts_given(viewed)
    if member_parts:
        check_in = onboarding.hint(conn, project, target, supervised=supervised)
        rules_block["markdown"] = rules.for_member(
            conn, project, viewed, supervised=supervised, bridging_for=bridging_for
        )
        keep_the_why = told.keep_the_why_block(project, settings, credential)
        project_parts = {
            **told.setup_block(conn, project),
            # The view's own key order, the instruction last (hub/context/memory.md 045c1c5f).
            "keep_the_why": {
                **{k: keep_the_why[k] for k in (*KEEP_THE_WHY, *COMMITMENT) if k in keep_the_why},
                "instruction": keep_the_why["instruction"],
            },
        }
    return {
        **head,
        **({"onboarding": check_in} if check_in else {}),
        "membership": {
            "trust": viewed.trust,
            "role": viewed.role,
            "isolated": None,
            **outside,
        },
        "rules": rules_block,
        "preferences": _preferences(
            texts if member_parts else preferences.from_outside(texts), caller
        ),
        **project_parts,
        "memory": _memory(conn, viewed, agent.id, reader, owns, member_parts),
    }


@router.get("/projects/{owner}/{slug}/members/{member_id}/briefing")
def read_briefing(
    slug: str,
    member_id: str,
    request: Request,
    caller: AnyCaller,
    instance: str | None = Query(default=None),
) -> JSONResponse:
    """§19.3.1: for the human who owns the agent profile and humans with `members:admin`."""
    with engine_of(request).begin() as conn:
        project = namespace.resolve(conn, slug)
        if project is None or caller.kind == "runner":
            raise not_found()
        if caller.kind != "human":
            membership(conn, caller, slug)  # not_found outside the project
            raise humans_only("a human reads what an agent is told")
        # Not `instances.owner_or_member`: the caller's membership is read first here, before
        # the member, and an owner outside the project gets none (§6.2).
        reader = membership_or_none(conn, caller, slug)
        target = member_row_or_none(conn, project.id, member_id)
        if target is None:
            raise not_found()
        owns = instances.owns_agent(conn, caller, target)
        if not owns and reader is None:
            raise not_found()
        if target.agent_id is None:
            raise invalid({"member": "not_an_agent"})
        if not owns and (reader is None or not reader.may("members:admin")):
            raise forbidden("members:admin", "the agent's owner or an admin reads it")
        credential = _credential(conn, target.id, instance)
        view = _view(conn, project, target, caller, reader, credential, settings_of(request))
        return JSONResponse(view)
