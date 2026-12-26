"""The parts that tell an agent who it is and how to work, shared by the resume packet
(docs/api.md §5.2, `routes/me_session.py`) and the view of what it is told (§19.3.1,
`routes/briefing_view.py`).

Each builder makes one part the two say alike; each route keeps its own further keys and their
order, and adds what only it carries. Neither reuses the packet's own builder, which locks the
project, marks events delivered and reads the caller's credential (hub/context/memory.md
045c1c5f).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection

from maity_hub import access, briefing_layers, ktw_skill, mentions, restricted, rules, setup_cards
from maity_hub.access import Membership
from maity_hub.config import Settings
from maity_hub.member_views import isolated


def me_block(agent: Any, owner: Any) -> dict[str, Any]:
    """The first keys of `me`, alike in every packet and view: who the agent is (§6.3)."""
    return {
        "member_id": agent.id,
        "handle": agent.handle,
        "name": mentions.global_name(owner.handle, agent.handle),
        "display_name": agent.display_name,
    }


def project_head(project: Any, full_name: str) -> dict[str, Any]:
    """The project's head: what an isolated agent still reads of it (§6.2), and the first keys
    of the packet's `project` after `language`."""
    return {
        "id": project.id,
        "full_name": full_name,
        "slug": project.slug,
        "name": project.name,
        "state": project.state,
    }


def isolated_packet(mine: Membership, full_name: str) -> dict[str, Any]:
    """`membership` and `project` of what an isolated agent gets (§6.2): why every other call is
    refused, and the project's head; nothing of the members, memory, work or events."""
    return {
        "membership": {"trust": mine.trust, "role": mine.role, "isolated": isolated(mine.row)},
        "project": project_head(mine.project, full_name),
    }


def member_parts_given(mine: Membership) -> bool:
    """Whether the membership's resume carries the parts only a member gets: `onboarding`, the
    rules' text, `setup`, `keep_the_why`, the humans' preferences and the project's memory
    stores. Not for an agent with trust `outside`, which reads the project as its owner reads
    it from outside (§2.3 "Outside"): the packet leaves them out or narrows them
    (`me_session._packet`, `_from_outside`), and the view of what the agent is told (§19.3.1)
    does the same."""
    return not access.reads_from_outside(mine)


def setup_block(conn: Connection, project: Any) -> dict[str, Any]:
    """`setup` (§5.2): present only while a setup card waits."""
    waiting = setup_cards.waiting(conn, project.id)
    return {"setup": waiting} if waiting else {}


def briefing_block(
    conn: Connection, project: Any, mine: Membership, *, bridging: bool, view: bool = False
) -> tuple[briefing_layers.Assembled, dict[str, Any]]:
    """The membership's assembled layers (§6.28) and, from them, `membership.briefing` as layers
    (`briefing_layers.layers`, §5.2); `view` for the view of §19.3.1. An agent from outside reads
    none of the project's briefings (§2.3)."""
    built = briefing_layers.assemble(
        conn,
        project,
        mine.row,
        bridging=bridging,
        restricted=mine.id in restricted.resolve(conn, project),
    )
    shown = briefing_layers.layers(conn, built, view=view, outside=access.reads_from_outside(mine))
    return built, shown


def keep_the_why_block(project: Any, settings: Settings, credential: Any) -> dict[str, Any]:
    """`keep_the_why` (§5.2, §6.23): the loading part, the commitment with a `credential`, and
    the instruction while the project uses Keep the Why."""
    return {
        **ktw_skill.loading_block(project, settings, credential),
        "instruction": rules.KEEP_THE_WHY if project.keep_the_why else None,
    }
