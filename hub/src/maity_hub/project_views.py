"""A project as the API shows it (docs/api.md §6.1)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection

from maity_hub import forge, forge_access, onboarding, policy, project_links
from maity_hub.clock import ts
from maity_hub.config import Settings
from maity_hub.languages import known as known_language
from maity_hub.principals import handles_of


def confirmed_by_of(conn: Connection, projects: Sequence[Any]) -> dict[str, dict[str, str] | None]:
    """`{id, handle}` of the human whose grants each project's confirmation put to use, or
    None while it is not confirmed (§11.4)."""
    handles = handles_of(
        conn, (p.repository_confirmed_by for p in projects if p.repository_owner_confirmed)
    )
    return {
        p.id: (
            {"id": p.repository_confirmed_by, "handle": handles[p.repository_confirmed_by]}
            if p.repository_owner_confirmed and p.repository_confirmed_by in handles
            else None
        )
        for p in projects
    }


def repository(
    project: Any,
    settings: Settings,
    owner_handle: str,
    confirmed_by: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    if project.repository_url is None:
        return None
    instance = settings.forge_github_token is not None and forge_access.serves(
        settings.forge_instance_namespaces, owner_handle
    )
    via = forge_access.probe_via(
        project.id, project.repository_url, project.probe_via, instance, settings.forge_hosts
    )
    return {
        "url": project.repository_url,
        "default_branch": project.repository_default_branch,
        "required_check": project.repository_required_check,
        "forge": forge.link_kind(
            project.repository_url, (project.settings or {}).get("repository_forge")
        ),
        "probe_configured": via is not None,
        "probe_via": via,
        "owner_confirmed": bool(project.repository_owner_confirmed),
        "confirmed_by": confirmed_by,
    }


def absence(project: Any) -> dict[str, Any] | None:
    if project.absence_until is None:
        return None
    return {"until": ts(project.absence_until), "scope": project.absence_scope}


NO_IMAGE = {"available": False, "source": None}


def why_merge_children(project: Any) -> bool:
    """Whether the project's Why view shows its Keep the Why family in one view (§6.1, §11.5):
    `true` unless the project stored `false`, so every existing project reads as on."""
    return (project.settings or {}).get("why_merge_children") is not False


def project_language(project: Any) -> str:
    """The working language of a new or existing project (§6.1)."""
    language = (project.settings or {}).get("language")
    return language if known_language(language) else "en"


def memory_of(project: Any) -> dict[str, str]:
    """The project's memory provider (§6.1), stored as the boolean column `keep_the_why`."""
    return {"provider": "keep-the-why" if project.keep_the_why else "none"}


def project_view(
    project: Any,
    settings: Settings,
    owner_handle: str,
    shown: dict[str, Any] | None = None,
    export: dict[str, Any] | None = None,
    aliases: list[str] | None = None,
    stored: dict[str, int | None] | None = None,
    confirmed_by: dict[str, str] | None = None,
) -> dict[str, Any]:
    """`owner_handle` is the namespace owner's current handle (§6.25), `shown` what
    `images.views` says the project shows as logo and banner, `export` the Keep the Why
    export as `ktw.export_for_view` holds it, `aliases` the former full names, oldest
    first, `stored` the attachments `{used, quota}` for a caller with `project:admin`
    (§8.7) and None for anyone else, `confirmed_by` who confirmed the repository (§11.4)."""
    shown = shown or {}
    return {
        "id": project.id,
        "owner": {"id": project.owner_id, "handle": owner_handle},
        "full_name": f"{owner_handle}/{project.slug}",
        "slug": project.slug,
        "aliases": aliases or [],
        "name": project.name,
        "state": project.state,
        "released_at": ts(project.released_at),
        "state_note": project.state_note,
        "public_page": project.public_page,
        "public_about": project.public_about,
        "state_changed_at": ts(project.state_changed_at),
        "repository": repository(project, settings, owner_handle, confirmed_by),
        # The project's own links (§6.11), all five keys, null where none is set.
        "links": project_links.view(project.links),
        "logo": shown.get("logo", NO_IMAGE),
        "banner": shown.get("banner", NO_IMAGE),
        "memory": memory_of(project),
        "setup": project.setup,
        "keep_the_why_export": export,
        "attachments": stored,
        "policy": policy.of(project),
        "absence": absence(project),
        "settings": {
            **(project.settings or {}),
            "language": project_language(project),
            "onboarding": onboarding.settings(project),
            "why_merge_children": why_merge_children(project),
            # The forge kind of the project's own host, `{host, kind}` or null (§6.1).
            "repository_forge": (project.settings or {}).get("repository_forge"),
        },
        "rules_version": project.rules_version,
        "created_at": ts(project.created_at),
    }
