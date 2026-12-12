"""A stand-in for the one GitLab read the project token store needs (docs/api.md §17.4.1).

The GitLab client is its own card (GitLab 2/8, `maity_hub.gitlab`), built in parallel with
the token store (GitLab 3/8). Until it lands, this module is the whole interface between
them: `read_token` and the shape it answers. Wiring the client is replacing the body of
`read_token` with a call into it; nothing else in the token store knows how GitLab is asked.

What the client is to read, with the token, from `https://{host}/api/v4` of the URL the owner
checked and nowhere else, following no redirect (§11.1, §17.4.1):

- the token itself (`GET /personal_access_tokens/self`): its scopes, its expiry date and
  whether it is active;
- whose token it is (`GET /user`): a project access token's bot names the project it belongs
  to, a group token's bot a group, and a personal token is no bot at all;
- the project at the checked path (`GET /projects/{path}`): its id, and the token's numeric
  access level in it.

Until then `read_token` answers as GitLab not answering: `PUT …/forge/token` is
`503 forge_unavailable` and stores nothing. That is the one safe answer of a missing client:
no token is ever stored unchecked.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from maity_hub import forge


@dataclass(frozen=True)
class TokenRead:
    """What GitLab says of a token presented for one project. Every field is GitLab's own
    answer, read as data: the store judges it (`forge_project_tokens.judge`), and never
    forwards a string of it but the scopes of an accepted token."""

    # The token's scopes as GitLab lists them.
    scopes: tuple[str, ...]
    # Its expiry date; None for a token that does not expire.
    expires_at: date | None
    # False for a revoked or expired token GitLab still describes.
    active: bool
    # Whose token it is: `project` (a project access token), `group` (a group access
    # token) or `personal`; anything else is no project access token.
    kind: str
    # For a project access token, the id of the project it belongs to; else None.
    token_project_id: int | None
    # The id of the project at the checked path, as GitLab answers it to this token.
    project_id: int | None
    # The token's numeric access level in that project (GitLab's 10 Guest, 20 Reporter,
    # ...); None when GitLab names none.
    access_level: int | None


class TokenRefusedError(Exception):
    """GitLab answered, and refused the token (401, or 403 and 404 on the token's own read):
    a wrong, revoked or expired token, or one with no access to the project."""


def read_token(host: str, path: str, token: str) -> TokenRead:
    """Ask `https://{host}/api/v4` about `token` for the project at `path`. `TokenRefusedError`
    when GitLab refuses it, `forge.ForgeUnavailableError` when GitLab does not answer.

    The stub: the client is not built yet, so GitLab never answers."""
    del host, path, token  # not sent anywhere: there is no client yet
    raise forge.ForgeUnavailableError("the GitLab client is not built yet")
