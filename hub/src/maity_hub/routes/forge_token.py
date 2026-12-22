"""A GitLab project's access token (docs/api.md §17.4.1): `GET`, `PUT` and `DELETE
…/forge/token`, for humans only. The store is `maity_hub.forge_project_tokens`."""

from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from maity_hub import events, forge, forge_project_tokens, orgs, project_names, releases
from maity_hub.access import Membership, membership
from maity_hub.auth import second_factor
from maity_hub.deps import HumanCaller, engine_of, reader_of, settings_of
from maity_hub.errors import (
    ApiError,
    invalid,
    probe_not_configured,
    require_secret_key,
)
from maity_hub.models import Strict
from maity_hub.namespace import ProjectRoute
from maity_hub.routes.projects import _same_repository

router = APIRouter(route_class=ProjectRoute)

PATH = "/projects/{owner}/{slug}/forge/token"


class TokenIn(Strict):
    token: str = Field(min_length=1, max_length=255, repr=False)
    # The repository URL the owner saw, as long as creation takes one (§6.1).
    url: str = Field(min_length=1, max_length=forge.INPUT_URL_MAX)


def _well_formed(token: str) -> None:
    """A token is printable ASCII without spaces (`!` to `~`), as GitLab issues one: anything
    else (a line break, a control or non-ASCII character, a space) is `invalid`,
    `token: malformed`, before the hub reads anything or sends the token anywhere (§17.4.1).
    It would only ever be refused by GitLab, and a line break in a header value is not sent."""
    if not all("!" <= char <= "~" for char in token):
        raise invalid({"token": "malformed"}, "the token is printable ASCII without spaces")


def _namespace_owner(mine: Membership) -> bool:
    """Whether the caller is the namespace owner of a human's project (§6.25); for an
    organisation's project its role in the organisation decides (`orgs.role_of`, §11.4). A
    human's membership: `HumanCaller` admits no agent, and so no proxy and no bridge acting
    for one."""
    project = mine.project
    if project.owner_org_id is not None:
        return False
    return bool(mine.row.human_id == project.owner_id)


@router.get(PATH)
def get_token(slug: str, request: Request, caller: HumanCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        mine.require("project:admin")
        return JSONResponse(
            forge_project_tokens.view(conn, mine.project.id, settings_of(request).secret_key)
        )


@router.put(PATH)
def put_token(slug: str, body: TokenIn, request: Request, caller: HumanCaller) -> JSONResponse:
    """Check the token with GitLab, then store it only while what the check started from
    holds (§17.4.1). Nothing is stored on any refusal, and the token is never answered."""
    _well_formed(body.token)
    settings = settings_of(request)
    engine = engine_of(request)
    with engine.begin() as conn:  # before the token goes to GitLab
        mine = membership(conn, caller, slug)
        project = mine.project
        # No `humans_only` text: `HumanCaller` admits no agent (`this endpoint is for humans`).
        project_names.require_namespace_owner(
            conn,
            mine,
            humans=None,
            others="only the project's namespace owner sets its GitLab token",
        )
        second_factor.require_step_up(conn, settings, caller)  # §2.8.4
        if project.repository_url is None or not _same_repository(body.url, project.repository_url):
            # GitLab is not called: the token only ever goes to the host the owner saw.
            raise forge_project_tokens.repository_changed(project.repository_url)
        reason = forge_project_tokens.gitlab_refusal(settings.forge_hosts, project)
        if reason is not None:
            raise probe_not_configured(reason)
        key = require_secret_key(settings.secret_key)
        checked = forge_project_tokens.Checked(
            project_id=project.id,
            url=project.repository_url,
            owner_id=project.owner_id,
            org_id=project.owner_org_id,
            human_id=mine.row.human_id,
        )
        actor = caller.actor(mine.id)
    try:
        # No connection held while GitLab is asked.
        read = forge_project_tokens.check(checked.url, body.token, settings.forge_hosts)
    except forge.ForgeUnavailableError:
        raise ApiError(503, "forge_unavailable", "GitLab did not answer") from None
    with events.transaction(engine) as conn:
        shown = forge_project_tokens.save(conn, key, checked, body.token, read, actor)
        # The token is the GitLab project's probe source: readiness may turn either way.
        releases.recheck(conn, checked.project_id, reader_of(request))
    return JSONResponse(shown)


@router.delete(PATH)
def delete_token(slug: str, request: Request, caller: HumanCaller) -> JSONResponse:
    """Remove the token, with no step-up; with none stored the unconfigured shape and no
    event (§17.4.1)."""
    settings = settings_of(request)
    with events.transaction(engine_of(request)) as conn:
        mine = membership(conn, caller, slug)
        found_owner = mine.project.owner_org_id
        if found_owner is not None:  # the organisation's row before the project's (§6.26)
            orgs.lock(conn, found_owner)
        locked = events.lock_project(conn, mine.project.id)
        if locked.owner_org_id != found_owner:
            raise orgs.project_moved()
        # Who the caller is now, read under the locks: a removal or a lowering committed since
        # the first read (§6.2) is what decides, never the membership read before them.
        again = membership(conn, caller, slug)
        if again.project.id != locked.id:
            raise orgs.project_moved()
        mine = replace(again, project=locked)
        owner = (
            orgs.role_of(conn, found_owner, mine.row.human_id) == "owner"
            if found_owner is not None
            else _namespace_owner(mine)
        )
        if not owner:
            mine.require("project:admin")
        forge_project_tokens.remove(conn, mine.project.id, caller.actor(mine.id), mine.principal_id)
        releases.recheck(conn, mine.project.id, reader_of(request))  # the source went with it
        return JSONResponse(forge_project_tokens.view(conn, mine.project.id, settings.secret_key))
