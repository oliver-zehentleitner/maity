"""docs/api.md §12: the endpoint index and the hub's API routes name the same endpoints."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest

CONTRACT = Path(__file__).parents[2] / "docs" / "api.md"
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

# In the index without a route of the API, each for a reason. Remove an entry when its route
# comes: the test fails on an entry that no longer applies. One entry per line, sorted by method
# and path, its reason on the same line: a pull request adding or removing an entry touches only
# its own line, so parallel ones conflict here only when they change neighbouring lines.
NOT_ROUTED = {
    ("DELETE", "/me/forge/credentials/{}"),  # no route yet: tsk-jba3579ve828, forge credentials
    ("DELETE", "/me/identities/{}"),  # no route yet: tsk-0w4vqp95bmfr, sign-in providers
    ("DELETE", "/projects/{}/{}/duties/{}"),  # no route yet: tsk-qk2ywz5ak1yv, agent calendar
    ("DELETE", "/projects/{}/{}/members/{}/instances/{}"),  # no route yet: tsk-jrwpngsn584f, detach
    ("DELETE", "/projects/{}/{}/milestones/{}"),  # no route yet: tsk-k6a4bnnc4wct, milestones
    ("DELETE", "/projects/{}/{}/pulls/{}/watch"),  # no route yet: tsk-rhgzcjqcfb9s, PR watches
    ("DELETE", "/projects/{}/{}/tasks/{}/objection-hold"),  # no route yet: tsk-4xqfxezvz0dh
    ("DELETE", "/runner/placements/{}/handover"),  # no route yet: tsk-j9e0yapj21wj
    ("GET", "/agents/{}/forge-credentials"),  # no route yet: tsk-jba3579ve828, forge credentials
    ("GET", "/agents/{}/usage"),  # no route yet: tsk-m6sq1g0xwwn5, usage
    ("GET", "/auth/oauth/signup"),  # no route yet: tsk-0w4vqp95bmfr, sign-in providers
    ("GET", "/me/events"),  # no route yet: tsk-jrwpngsn584f, one stream over every project
    ("GET", "/me/forge/credential-defaults"),  # no route yet: tsk-jba3579ve828
    ("GET", "/me/forge/credentials"),  # no route yet: tsk-jba3579ve828, forge credentials
    ("GET", "/me/forge/credentials/{}"),  # no route yet: tsk-jba3579ve828, forge credentials
    ("GET", "/me/identities"),  # no route yet: tsk-0w4vqp95bmfr, sign-in providers
    ("GET", "/openapi.json"),  # the machine form describes the routes, not itself
    ("GET", "/projects/{}/{}/duties"),  # no route yet: tsk-qk2ywz5ak1yv, agent calendar
    ("GET", "/projects/{}/{}/duties/{}"),  # no route yet: tsk-qk2ywz5ak1yv, agent calendar
    ("GET", "/projects/{}/{}/duties/{}/occurrences"),  # no route yet: tsk-qk2ywz5ak1yv
    ("GET", "/projects/{}/{}/duty-occurrences"),  # no route yet: tsk-qk2ywz5ak1yv
    ("GET", "/projects/{}/{}/members/{}/usage"),  # no route yet: tsk-m6sq1g0xwwn5, usage
    ("GET", "/projects/{}/{}/milestones"),  # no route yet: tsk-k6a4bnnc4wct, milestones
    ("GET", "/projects/{}/{}/milestones/{}"),  # no route yet: tsk-k6a4bnnc4wct, milestones
    ("GET", "/projects/{}/{}/pulls/watches"),  # no route yet: tsk-rhgzcjqcfb9s, PR watches
    ("GET", "/projects/{}/{}/tasks/{}/usage"),  # no route yet: tsk-m6sq1g0xwwn5, usage
    ("GET", "/runner/placements/{}/handover"),  # no route yet: tsk-j9e0yapj21wj
    ("PATCH", "/me/forge/credentials/{}"),  # no route yet: tsk-jba3579ve828, forge credentials
    ("PATCH", "/projects/{}/{}/conversations/{}/participants/{}"),  # no route yet: tsk-r97n4e6v4kaz
    ("PATCH", "/projects/{}/{}/duties/{}"),  # no route yet: tsk-qk2ywz5ak1yv, agent calendar
    ("PATCH", "/projects/{}/{}/milestones/{}"),  # no route yet: tsk-k6a4bnnc4wct, milestones
    ("PATCH", "/projects/{}/{}/outsiders/{}"),  # no route yet: the outsider's own quota (§3.1)
    ("POST", "/agents/{}/instances/{}/revoke"),  # no route yet: tsk-jrwpngsn584f, revoke everywhere
    ("POST", "/auth/oauth/signup"),  # no route yet: tsk-0w4vqp95bmfr, sign-in providers
    ("POST", "/me/address-confirmation"),  # no route yet: tsk-0w4vqp95bmfr, unconfirmed accounts
    ("POST", "/me/address-confirmation/confirm"),  # no route yet: tsk-0w4vqp95bmfr
    ("POST", "/me/forge/credentials"),  # no route yet: tsk-jba3579ve828, forge credentials
    ("POST", "/me/identities/{}/start"),  # no route yet: tsk-0w4vqp95bmfr, sign-in providers
    ("POST", "/me/session/end"),  # no route yet: tsk-se1nv97anxn1, a session that ends
    ("POST", "/projects/{}/{}/claims/renew"),  # no route yet: tsk-p55zyn4pz0wd
    ("POST", "/projects/{}/{}/duties"),  # no route yet: tsk-qk2ywz5ak1yv, agent calendar
    ("POST", "/projects/{}/{}/duty-occurrences/{}/done"),  # no route yet: tsk-qk2ywz5ak1yv
    ("POST", "/projects/{}/{}/duty-occurrences/{}/skip"),  # no route yet: tsk-qk2ywz5ak1yv
    ("POST", "/projects/{}/{}/duty-occurrences/{}/snooze"),  # no route yet: tsk-qk2ywz5ak1yv
    ("POST", "/projects/{}/{}/duty-occurrences/{}/take"),  # no route yet: tsk-qk2ywz5ak1yv
    ("POST", "/projects/{}/{}/events/{}/forward"),  # no route yet: tsk-c7caka34dhkw, forward
    ("POST", "/projects/{}/{}/forge/webhook"),  # before the router: no credential, no CSRF (§17.4)
    ("POST", "/projects/{}/{}/members/{}/instances/{}/restart-request"),  # tsk-se1nv97anxn1
    ("POST", "/projects/{}/{}/milestones"),  # no route yet: tsk-k6a4bnnc4wct, milestones
    ("POST", "/projects/{}/{}/placements/{}/handover"),  # no route yet: tsk-j9e0yapj21wj
    ("POST", "/projects/{}/{}/placements/{}/nudge"),  # no route yet: tsk-j9e0yapj21wj
    ("POST", "/projects/{}/{}/placements/{}/replace"),  # no route yet: tsk-j9e0yapj21wj
    ("POST", "/runner/placements/{}/forge-credential"),  # no route yet: tsk-jba3579ve828
    ("POST", "/runner/placements/{}/forge/merge-authorization"),  # no route yet: tsk-jba3579ve828
    ("POST", "/runner/placements/{}/forge/operations"),  # no route yet: tsk-jba3579ve828
    ("POST", "/runner/placements/{}/usage"),  # no route yet: tsk-m6sq1g0xwwn5, usage
    ("PUT", "/agents/{}/forge-credentials"),  # no route yet: tsk-jba3579ve828, forge credentials
    ("PUT", "/me/forge/credential-defaults"),  # no route yet: tsk-jba3579ve828
    ("PUT", "/me/forge/credentials/{}/token"),  # no route yet: tsk-jba3579ve828
    ("PUT", "/projects/{}/{}/pulls/{}/watch"),  # no route yet: tsk-rhgzcjqcfb9s, PR watches
    ("PUT", "/runner/placements/{}/handover"),  # no route yet: tsk-j9e0yapj21wj
}

# Routes the contract no longer names, removed with the hub change of the same card. Remove an
# entry when its route goes: the test fails on an entry that no longer applies.
UNLISTED: set[tuple[str, str]] = set()


def _index() -> set[tuple[str, str]]:
    """Method and path of the rows of §12. A row outside the API says so, and has no route here.
    Every span counts: a shorthand like `…/steps` would name no route, and so fails the test."""
    text = CONTRACT.read_text(encoding="utf-8").split("## 12. Endpoint index", 1)[1]
    rows = set()
    for line in text.split("\n## 13", 1)[0].splitlines():
        cells = line.split(" | ")
        methods = [m.strip() for m in cells[0].strip("| ").split(",")]
        if len(cells) < 3 or not set(methods) <= set(METHODS):
            # Only the table's head and its rule may go unread: a row of another form names
            # no route the test would check, so it fails here instead of passing unseen.
            head = line.startswith("| Method |") or re.fullmatch(r"\|[-| ]+\|", line)
            assert not line.startswith("|") or head, f"a §12 row that does not parse: {line}"
            continue
        if cells[1].endswith("(outside the API)"):
            continue
        paths = re.findall(r"`([^`]*)`", re.sub(r"\([^)]*\)", "", cells[1]))
        assert paths, f"a §12 row that names no path: {line}"  # else it would check nothing
        for path in paths:
            rows |= {(method, _plain(path)) for method in methods}
    return rows


def _plain(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path.split("?")[0])


def _routes(openapi: dict[str, Any]) -> set[tuple[str, str]]:
    return {
        (method.upper(), _plain(path.removeprefix("/api/v1")))
        for path, operations in openapi["paths"].items()
        if path.startswith("/api/v1/")
        for method in operations
        if method.upper() in METHODS
    }


@pytest.mark.parametrize(
    "row", ["| UNKNOWN | `/x` | what |", "| GET | /not-real | without its backticks |"]
)
def test_a_row_the_index_cannot_read_fails_it(
    row: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row that names no route the test can read fails here, instead of checking nothing
    (fmzu at #1482)."""
    contract = tmp_path / "api.md"
    contract.write_text(
        "## 12. Endpoint index\n\n| Method | Path | What |\n|---|---|---|\n"
        f"| GET | `/me` | the caller |\n{row}\n\n## 13. Next\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys.modules[__name__], "CONTRACT", contract)
    with pytest.raises(AssertionError, match="§12 row that"):
        _index()


def test_the_index_and_the_routes_name_the_same_endpoints(client: Any) -> None:
    routes = _routes(client.get("/api/v1/openapi.json").json())
    index = _index()
    assert (
        routes - index == UNLISTED
    ), "routes the contract's index does not name, or a stale UNLISTED"
    assert index - routes == NOT_ROUTED, "index rows without a route, or a stale NOT_ROUTED"
