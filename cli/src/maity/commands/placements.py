"""The placement commands: `placement list`, `start`, `stop` and `restart` (§15.6), with
`runners` and `roles`, the project's runners and roles read alongside; split out of cli.py."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from maity import (
    onboarding,
    textsafe,
)
from maity.commands.common import (
    _done,
    _text,
    _whole,
)
from maity.session import (
    EXIT_OK,
    CommandError,
    Session,
    UsageError,
    _member_id,
    _members,
    _print_json,
    resolve_member,
)

# --- placements (docs/api.md §15.6), for agents with agents:propose ---------------------------


_grace = _whole(0, 900, "_grace")  # seconds


def _placements(session: Session) -> list[dict[str, Any]]:
    answer = session.client.call("GET", session.project_path("placements"))
    items = answer.get("items") if isinstance(answer, dict) else None
    return [p for p in items or [] if isinstance(p, dict)]


def _one(items: list[dict[str, Any]], which: str, keys: tuple[Callable[[Any], Any], ...],
         what: str) -> dict[str, Any]:  # fmt: skip
    """The one item `which` names: an exact match on the first key (the id) wins; otherwise
    the later keys, and more than one match is refused rather than guessed. Handles are only
    unique per owner, and an id is a valid handle."""
    for key in keys:
        found = [item for item in items if key(item) == which]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise CommandError(f"{textsafe.inline(which)} names more than one {what}; use the id")
    raise CommandError(f"no {what} {textsafe.inline(which)} in this project")


def _placement(session: Session, which: str) -> dict[str, Any]:
    """The active placement with id `which`, or the one of the member `which` names. The name
    is resolved against the whole member list first, aliases and the ambiguity rule included
    (§6.24, §8.6): the placements alone would pick one of two members sharing a name, or a
    current handle over another member's alias, for a call that stops an agent. An agent may
    run several placements, one per instance (§15.5): `<agent>#<instance>` names one, and an
    agent with several is refused with their ids rather than guessed."""
    placements = [p for p in _placements(session) if isinstance(p.get("id"), str)]
    exact = [p for p in placements if p["id"] == which]
    if len(exact) == 1:
        return exact[0]
    name, _, instance = which.partition("#")
    member = resolve_member(_members(session), name, strict=False)
    if member != name or any(textsafe.obj(p.get("agent")).get("id") == name for p in placements):
        found = [p for p in placements if textsafe.obj(p.get("agent")).get("id") == member]
        if instance:
            found = [p for p in found if p.get("instance") == instance]
        if len(found) > 1:
            ids = ", ".join(textsafe.inline(p["id"]) for p in found)
            raise CommandError(
                f"{textsafe.inline(which)} runs on more than one placement ({ids}); "
                "name the placement id or <agent>#<instance>"
            )
        if len(found) != 1:
            named = textsafe.inline(which) + (f" ({member})" if member != name else "")
            raise CommandError(f"no single active placement for {named} in this project")
        return found[0]
    # No member has that name: the placements' own handles, still refusing two matches.
    return _one(placements, which, (lambda p: textsafe.obj(p.get("agent")).get("handle"),),
                "active placement")  # fmt: skip


def _placement_line(p: dict[str, Any]) -> str:
    show = textsafe.inline
    agent = textsafe.obj(p.get("agent"))
    runner = textsafe.obj(p.get("runner"))
    reported = textsafe.obj(p.get("reported"))
    state_ = str(reported.get("state") or "not reported")
    if reported.get("reason"):
        state_ += f"/{reported['reason']}"
    pending = "" if p.get("reported_current", True) else " (pending)"
    # `<handle>#<instance>` once the pickup made the instance (§15.5).
    instance = f"#{show(p['instance'])}" if isinstance(p.get("instance"), str) else ""
    return (
        f"{show(p.get('id'))}  {onboarding.label(agent)}{instance} on "
        f"{show(runner.get('name') or runner.get('id'))}  {show(p.get('harness'))} "
        f"{show(p.get('mode'))}  desired {show(p.get('desired'))}, {show(state_)}{pending}"
    )


def cmd_placement_list(args: argparse.Namespace) -> int:
    placements = _placements(Session(args.options))
    if args.json:
        _print_json(placements)
        return EXIT_OK
    if not placements:
        print("no active placements")
    for placement in placements:
        print(_placement_line(placement))
    return EXIT_OK


def cmd_placement_start(args: argparse.Namespace) -> int:
    # Before the session and the member lookup, so a usage error sends nothing (A1994, A1996).
    if args.effort is not None and not args.effort:  # empty is not "the default"
        raise UsageError("--effort: name one of the runner's efforts, or leave it out")
    session = Session(args.options)
    body: dict[str, Any] = {
        "agent": {"id": _member_id(session, args.agent)},
        "runner": args.runner,
        "harness": args.tool,
        "reason": _text(args.reason, "--reason"),
    }
    if args.mode:
        body["mode"] = args.mode
    if args.model:
        body["model"] = args.model
    if args.effort is not None:
        body["effort"] = args.effort
    if args.target:
        body["target"] = args.target
    if args.clone or args.branch:
        body["workspace"] = {k: v for k, v in (("clone", args.clone), ("branch", args.branch)) if v}
    placement = session.client.call("POST", session.project_path("placements"), body=body)
    approval = textsafe.obj(textsafe.get(placement, "approval"))
    line = f"placement {textsafe.inline(textsafe.get(placement, 'id'))} created"
    if approval.get("status") == "pending":
        line += f"; waiting for consent (request {textsafe.inline(approval.get('request_id'))})"
    return _done(args, placement, line)


def cmd_placement_stop(args: argparse.Namespace) -> int:
    session = Session(args.options)
    placement = _placement(session, args.which)
    body: dict[str, Any] = {"desired": "stopped"}
    if args.grace is not None:
        body["stop_grace_seconds"] = args.grace
    path = session.project_path("placements", placement["id"])
    answer = session.client.call("PATCH", path, body=body)
    return _done(args, answer, f"placement {textsafe.inline(placement['id'])} stopping")


def cmd_placement_restart(args: argparse.Namespace) -> int:
    session = Session(args.options)
    placement = _placement(session, args.which)
    path = session.project_path("placements", placement["id"], "restart")
    body: dict[str, Any] = {}
    if args.rejoin:
        body["rejoin"] = True
    if args.fresh_session:
        body["fresh_session"] = True  # a reset (§15.6): a fresh harness session, same clone
    answer = session.client.call("POST", path, body=body)
    how = " on a fresh session" if args.fresh_session else ""
    return _done(args, answer, f"placement {textsafe.inline(placement['id'])} restarting{how}")


def cmd_runners(args: argparse.Namespace) -> int:
    session = Session(args.options)
    answer = session.client.call("GET", session.project_path("runners"))
    items = [r for r in (answer.get("items") if isinstance(answer, dict) else None) or []
             if isinstance(r, dict)]  # fmt: skip
    if args.json:
        _print_json(items)
        return EXIT_OK
    if not items:
        print("no runners attached to this project")
    for item in items:
        runner = textsafe.obj(item.get("runner")) or item  # the attachment carries the runner view
        caps = textsafe.obj(runner.get("capabilities"))
        tools = ", ".join(
            textsafe.inline(h.get("id"))
            for h in caps.get("harnesses") or []
            if isinstance(h, dict) and h.get("available")
        )

        def show(value: Any) -> str:
            return "-" if value is None else textsafe.inline(value)

        print(
            f"{show(runner.get('id'))}  {show(runner.get('name'))}  {show(runner.get('presence'))}"
            f"  {show(caps.get('running'))}/{show(caps.get('max_agents'))} running"
            f"  tools: {tools or '-'}"
        )
    return EXIT_OK


def cmd_roles(args: argparse.Namespace) -> int:
    """`GET …/roles` (§2.3): the built-in roles and the project's own, each with what it means
    and its scopes; a project role with the built-in role whose permissions it has; then what
    trust `owner` and `admin` add. Everything printed is the hub's answer: a project role's
    scopes are its base's as `builtin` lists them, and a hub that sends no `scopes` or `trusts`
    gets the lines without them. Read only: a project's roles are set by a human with
    `project:admin`, in the dashboard."""
    session = Session(args.options)
    answer = session.client.call("GET", session.project_path("roles"))
    if args.json:
        _print_json(answer)
        return EXIT_OK
    answer = textsafe.obj(answer)

    def entries(key: str) -> list[dict[str, Any]]:
        """The answer's list under `key`, its objects only; a value that is no list is none."""
        found = answer.get(key)
        return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []

    def listed(scopes: Any) -> str | None:
        """The scopes as one line, `none` for an empty list; None where the hub sent no list."""
        if not isinstance(scopes, list):
            return None
        return ", ".join(textsafe.inline(s) for s in scopes) or "none"

    def show(role: dict[str, Any], line: str, scopes: Any) -> None:
        description = role.get("description")
        print(f"  {line}: {textsafe.inline(description)}" if description else f"  {line}")
        if (held := listed(scopes)) is not None:
            print(f"    scopes: {held}")
        if args.guide and role.get("guide"):
            for quoted in textsafe.quote(role["guide"]):
                print(f"    {quoted}")

    builtin = entries("builtin")
    print("built-in roles")
    for role in builtin:
        show(role, textsafe.inline(role.get("name")), role.get("scopes"))
    base_scopes = {r["name"]: r.get("scopes") for r in builtin if isinstance(r.get("name"), str)}
    own = entries("custom")
    print("project roles" if own else "project roles: none")
    for role in own:
        base = role.get("base")
        show(
            role,
            f"{textsafe.inline(role.get('name'))} (permissions of {textsafe.inline(base)})",
            base_scopes.get(base) if isinstance(base, str) else None,
        )
    trusts = entries("trusts")
    if trusts:
        print("trusts")
    for trust in trusts:
        print(f"  {textsafe.inline(trust.get('name'))} adds: {listed(trust.get('adds')) or '-'}")
        if "agent" in trust:
            agent = trust["agent"]
            if agent is None:
                print("    an agent: never holds this trust")
            elif isinstance(agent, dict):
                adds, limited = agent.get("adds"), agent.get("limited")
                limited = limited if isinstance(limited, list) else []
                held = [
                    f"{textsafe.inline(s)} (limited)" if s in limited else textsafe.inline(s)
                    for s in (adds if isinstance(adds, list) else [])
                ]
                print(f"    an agent: {', '.join(held) or 'none'}")
        if "proxy_adds" in trust and trust["proxy_adds"] is None:
            print("    a proxy: never holds this trust")  # a proxy holds trust admin alone
        elif (proxy := listed(trust.get("proxy_adds"))) is not None:
            print(f"    a proxy: {proxy}")
    return EXIT_OK
