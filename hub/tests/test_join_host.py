"""docs/api.md §1.1, §3.1–3.3: the optional join host."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maity_hub import join_host, join_line
from maity_hub.config import DEFAULT_CLI_INSTALL, ConfigError, Settings, parse_join_url
from tests import factory, flow
from tests.conftest import ClientFactory

PUBLIC = "https://hub.example"
JOIN = "https://join.example"


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Any) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def join_client(make_client: ClientFactory, **overrides: Any) -> TestClient:
    return make_client(base_url=JOIN, join_url=JOIN, **overrides)


def hosted_human(make_client: ClientFactory, migrated: Any, handle: str) -> flow.Human:
    """A human logged in on the public host of an app that has a join host."""
    human_id = factory.human(migrated, handle)
    client = make_client(join_url=JOIN)
    login = factory.login_handle(client, handle)
    assert login.status_code == 200, login.text
    csrf = client.get("/api/v1/auth/session").json()["csrf_token"]
    return flow.Human(client, csrf, human_id, handle)


def create(owner: flow.Human, **body: Any) -> dict[str, Any]:
    body.setdefault("agent", {"handle": "agent-j", "display_name": "Agent J"})
    response = owner.post(f"/projects/{owner.handle}/maity/joins", body)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def token_of(created: dict[str, Any]) -> str:
    token: str = created["join_url"].rsplit("/", 1)[1]
    return token


# --- configuration --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "http://join.example",
        "https://join.example/j",
        "https://join.example/?x=1",
        "https://user@join.example",
        "https://hub.example",
        "https://hub.example.",
        "join.example",
    ],
)
def test_a_join_url_that_is_not_a_bare_https_host_stops_the_hub(value: str) -> None:
    with pytest.raises(ConfigError):
        parse_join_url(value, PUBLIC)


def test_a_join_url_is_normalised() -> None:
    assert parse_join_url("https://join.example/", PUBLIC) == JOIN
    assert parse_join_url("", PUBLIC) is None


@pytest.mark.parametrize(
    "value",
    [
        "https://join.example;Write-Output INJECTED",
        "https://join.example$(id)",
        "https://join.example`id`",
        "https://join_example.org",
        "https://-join.example",
        "https://join-.example",
        "https://join..example",
        "https://" + "a" * 64 + ".example",
        "https://[fe80::1%eth0$(printf PROBE)]",
        "https://[fe80::1%25eth0]",
        "https://join.example\tprintf",
        "https://join.exa\nmple",
        "https://join.example\n/",
        "https://join.exa\rmple",
        "https://bücher.example",
        "https://j\u0130.example",  # İ, \u0131 ı, \u017f ſ, \u212a K: each folds to an ASCII letter
        "https://j\u0131.example",
        "https://j\u017f.example",
        "https://j\u212a.example",
    ],
)
def test_a_join_host_that_is_no_dns_name_or_address_stops_the_hub(value: str) -> None:
    """The host goes into a shell line unquoted (`join_line`): letters, digits and hyphens per
    label, or an IP address, so no shell punctuation can reach it (nyh5 at #1236)."""
    with pytest.raises(ConfigError, match="MAITY_JOIN_URL's host must be a host name"):
        parse_join_url(value, PUBLIC)


@pytest.mark.parametrize(
    "value",
    ["https://join.example/\nprintf PROBE", "https://[192.0.2.7]", "https://join.example//"],
)
def test_a_join_url_the_earlier_checks_refuse_stops_the_hub_too(value: str) -> None:
    """These never reach the host check (a path, a bracket `urlsplit` cannot read): the routes
    are covered all the same (e5kk at #1486)."""
    with pytest.raises(ConfigError, match="MAITY_JOIN_URL (must be|is not a URL)"):
        parse_join_url(value, PUBLIC)


@pytest.mark.parametrize(
    "value",
    [
        "https://join.example",
        "https://Join.Example.",
        "https://xn--bcher-kva.example",
        "https://join.example:8443",
        "https://192.0.2.7",
        "https://[2001:db8::7]",
        "https://[2001:db8::7]:8443",
        "HTTPS://join.example",
    ],
)
def test_a_join_host_that_is_a_dns_name_or_an_address_is_taken(value: str) -> None:
    assert parse_join_url(value, PUBLIC) == value


# --- join links -------------------------------------------------------------------------------


def test_links_go_to_the_join_host_by_default(make_client: ClientFactory, migrated: Any) -> None:
    owner = hosted_human(make_client, migrated, "hosted")
    flow.project(owner)
    assert owner.get("/auth/session").json()["join_url"] == JOIN
    via_join = create(owner)
    assert via_join["via"] == "join"
    assert via_join["join_url"] == f"{JOIN}/{token_of(via_join)}"
    assert via_join["paste_lines"]["posix"].startswith("export PATH=")
    assert via_join["paste_lines"]["posix"].endswith(
        f"&& maity join {JOIN}/{token_of(via_join)} --code {via_join['code']}"
    )
    assert via_join["paste_lines"]["windows"].endswith(
        f"{{ maity join {JOIN}/{token_of(via_join)} --code {via_join['code']} }}"
    )
    via_public = create(owner, agent={"handle": "agent-p", "display_name": "P"}, via="public")
    assert via_public["join_url"] == f"{PUBLIC}/join/{token_of(via_public)}"
    listed = {
        j["id"]: j["via"]
        for j in owner.get(f"/projects/{owner.handle}/maity/joins").json()["items"]
    }
    assert listed == {via_join["id"]: "join", via_public["id"]: "public"}


def test_via_join_without_a_join_host_is_invalid(owner: flow.Human) -> None:
    response = owner.post(
        "/projects/maintainer/maity/joins",
        {"agent": {"handle": "agent-x", "display_name": "X"}, "via": "join"},
    )
    assert response.json()["error"]["details"]["fields"] == {"via": "no_join_host"}


# --- the join host's routes -------------------------------------------------------------------


def test_the_join_page_on_the_join_host(make_client: ClientFactory, owner: flow.Human) -> None:
    token = token_of(create(owner))
    page = join_client(make_client).get(f"/{token}")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/markdown")
    assert f"{JOIN}/{token}; then" in page.text  # the exchange posts to the same URL
    assert f"maity join {JOIN}/{token} --code" in page.text
    assert f"{PUBLIC}/api/v1/help" in page.text  # everything after it is public
    html = join_client(make_client).get(f"/{token}", headers={"Accept": "text/html"})
    assert html.headers["content-type"].startswith("text/html")
    assert f'href="{PUBLIC}/"' in html.text
    public = make_client().get(f"/join/{token}")
    assert f"{PUBLIC}/api/v1/join/{token}; then" in public.text  # both shapes stay valid


def test_the_exchange_on_the_join_host_ignores_credentials_and_cookies(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    created = create(owner)
    client = join_client(make_client)
    client.cookies.set("maity_session", "anything")
    response = client.post(
        f"/{token_of(created)}",
        json={"code": created["code"], "client": "curl"},
        headers={"Authorization": "Bearer whatever"},
    )
    assert response.status_code == 201, response.text
    assert response.headers["Maity-Hub"] == PUBLIC
    assert "set-cookie" not in response.headers
    assert response.text.startswith("mty1.")


def test_a_dead_link_says_so(make_client: ClientFactory, owner: flow.Human) -> None:
    created = create(owner)
    owner.delete(f"/projects/maintainer/maity/joins/{created['id']}")
    dead = join_client(make_client).get(f"/{token_of(created)}")
    assert dead.status_code == 404 and dead.headers["Maity-Error"] == "not_found"
    assert "no longer works" in dead.text and "new join line" in dead.text
    html = join_client(make_client).get(f"/{token_of(created)}", headers={"Accept": "text/html"})
    assert html.status_code == 404 and "<h1>This join link no longer works</h1>" in html.text
    unknown = join_client(make_client).get("/" + "A" * 22)
    assert unknown.status_code == 404 and unknown.text == dead.text  # never says why
    # The same page as the public host's `/join/{token}` (§3.2), apart from the dashboard link.
    public = make_client(join_url=JOIN).get(f"/join/{token_of(created)}")
    assert public.status_code == 404 and public.text == dead.text
    exchange = join_client(make_client).post(
        f"/{token_of(created)}", json={"code": created["code"], "client": "curl"}
    )
    assert exchange.status_code == 404 and exchange.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/join/" + "A" * 22,
        "/api/v1/help",
        "/api/v1/health",
        "/r/xyz",
    ],
)
def test_every_other_get_goes_to_the_public_start_page(
    make_client: ClientFactory, path: str
) -> None:
    client = join_client(make_client)
    get = client.get(path, follow_redirects=False)
    head = client.request("HEAD", path, follow_redirects=False)
    assert (get.status_code, get.headers["location"]) == (302, f"{PUBLIC}/")
    assert (head.status_code, head.headers["location"]) == (
        get.status_code,
        get.headers["location"],
    )
    assert head.content == b""


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PUT", "/" + "A" * 22),
        ("DELETE", "/"),
        ("POST", "/api/v1/join/" + "A" * 22),
        ("POST", "/api/v1/runners/pair/xyz"),
        ("POST", "/api/v1/auth/login"),
    ],
)
def test_every_other_method_is_not_found(
    make_client: ClientFactory, method: str, path: str
) -> None:
    response = join_client(make_client).request(method, path, json={})
    assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")


def test_the_public_host_is_unchanged(make_client: ClientFactory, owner: flow.Human) -> None:
    client = make_client(join_url=JOIN)
    assert client.get("/api/v1/help").status_code == 200
    token = token_of(create(owner))
    assert client.get(f"/join/{token}").status_code == 200
    assert client.get(f"/{token}", follow_redirects=False).status_code != 302


def test_the_log_masks_the_join_hosts_token(
    make_client: ClientFactory, owner: flow.Human, caplog: pytest.LogCaptureFixture
) -> None:
    token = token_of(create(owner))
    with caplog.at_level(logging.INFO, logger="maity_hub.access"):
        join_client(make_client).get(f"/{token}")
    lines = [r.getMessage() for r in caplog.records if r.name == "maity_hub.access"]
    assert [re.sub(r" ms=\d+", " ms=N", line) for line in lines] == [
        "GET /join/… 200 ms=N route=/join/{token}"
    ]
    assert not any(token in line for line in lines)


@pytest.mark.parametrize(
    ("method", "suffix", "status"), [("HEAD", "", 404), ("GET", "/", 302), ("PUT", "", 404)]
)
def test_the_log_masks_a_token_that_was_not_rewritten(
    make_client: ClientFactory,
    owner: flow.Human,
    caplog: pytest.LogCaptureFixture,
    method: str,
    suffix: str,
    status: int,
) -> None:
    token = token_of(create(owner))
    with caplog.at_level(logging.INFO, logger="maity_hub.access"):
        join_client(make_client).request(method, f"/{token}{suffix}", follow_redirects=False)
    lines = [r.getMessage() for r in caplog.records if r.name == "maity_hub.access"]
    assert len(lines) == 1
    assert re.fullmatch(rf"{method} /…{suffix} {status} ms=\d+ route=\S+", lines[0])
    assert token not in lines[0]


@pytest.mark.parametrize(
    "host",
    [
        "join.example.",
        "join.example.:443",
        "join.example:80",
        "join.example:0443",
        "JOIN.example:x",
    ],
)
def test_a_variant_of_the_join_host_is_the_join_host(
    make_client: ClientFactory, owner: flow.Human, migrated: Any, host: str
) -> None:
    factory.human(migrated, "variant")
    client = join_client(make_client)
    headers = {"Host": host}
    help_ = client.get("/api/v1/help", headers=headers, follow_redirects=False)
    assert help_.status_code == 302 and help_.headers["location"] == f"{PUBLIC}/"
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "variant@example.org", "password": factory.PASSWORD},
        headers=headers,
    )
    assert login.status_code == 404 and "set-cookie" not in login.headers
    token = token_of(create(owner))
    assert client.get(f"/{token}", headers=headers).status_code == 200


@pytest.mark.parametrize(
    ("headers", "on_join_host"),
    [
        ([(b"host", b"join.example")], True),
        # Only the header name as the ASGI server passes it, lower case, is read: a name in
        # another case is no `Host` here, whatever it names.
        ([(b"Host", b"join.example")], False),
        ([(b"HOST", b"join.example")], False),
        ([(b"Host", b"hub.example"), (b"host", b"join.example")], True),
        # Of two lower-case lines the first decides.
        ([(b"host", b"join.example"), (b"host", b"hub.example")], True),
        ([(b"host", b"hub.example"), (b"host", b"join.example")], False),
        ([], False),
    ],
)
def test_the_join_host_is_chosen_by_the_first_lower_case_host_line(
    settings: Settings, headers: list[tuple[bytes, bytes]], on_join_host: bool
) -> None:
    joined = replace(settings, join_url="https://join.example")
    assert join_host.is_join_host({"headers": headers}, joined) is on_join_host


def test_a_multi_line_install_line_stops_the_hub() -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({"MAITY_CLI_INSTALL": "pipx install maity\nrm -rf ~"})
    assert Settings.from_env({"MAITY_CLI_INSTALL": "  "}).cli_install == DEFAULT_CLI_INSTALL


def test_pairing_lines_stay_on_the_public_url(make_client: ClientFactory, migrated: Any) -> None:
    owner = hosted_human(make_client, migrated, "hosted")
    enrolled = owner.post("/runners/enrollments", {"name": "box"}).json()
    assert enrolled["pair_url"].startswith(f"{PUBLIC}/r/")


# --- the page's path and install line (#104, #113) ------------------------------------------


def test_the_page_lives_at_join_and_the_short_path_is_gone(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    token = token_of(create(owner))
    client = make_client()
    assert client.get(f"/join/{token}").status_code == 200
    # `/j/<token>` was an alias; now it is a dashboard path, the app shell (§16.11).
    short = client.get(f"/j/{token}")
    assert "text/markdown" not in short.headers.get("content-type", "")


def test_the_page_names_the_instances_install_line_and_the_state_directory(
    make_client: ClientFactory, owner: flow.Human
) -> None:
    token = token_of(create(owner))
    page = make_client(cli_install="pipx install maity-fork").get(f"/join/{token}").text
    assert (
        'export PATH="$PATH:${PIPX_BIN_DIR:-$HOME/.local/bin}" '
        "&& { command -v maity >/dev/null 2>&1 || { { command -v pipx >/dev/null 2>&1 || "
    ) in page
    assert "&& { pipx install maity-fork; }; }; } && maity join https://hub.example/join/" in page
    assert "~/.local/share/maity-venv/bin/pip install maity-fork" in page
    assert "--code <code>" in page and "pipx ensurepath" in page
    # `pip install --user` is no longer offered: Debian and Ubuntu refuse it (PEP 668).
    assert "`pip install --user` with the same target" not in page and "(PEP 668)" in page
    assert "Python 3.11 or newer" in page.replace("\n", " ")
    assert page.index("Python 3.11 or newer") < page.index("```sh\nexport PATH=")
    assert re.search(r'export MAITY_STATE_DIR="\$HOME/\.local/state/maity/[^/"]+/agent-j"', page)
    assert "pipx install maity\n" not in page
    help_text = make_client(cli_install="pipx install maity-fork").get("/api/v1/help").text
    assert "(`pipx install maity-fork`)" in help_text
    assert "&& { pipx install maity-fork; }; }; }" in help_text and "pipx ensurepath" in help_text


# --- a person's invitation (§1.1, §3.4) ---------------------------------------------------------

INVITED = "9fK2" + "a" * 18  # a token's shape: 22 of [A-Za-z0-9_-]


def test_an_invitation_link_redirects_to_the_invitation_page(make_client: ClientFactory) -> None:
    response = join_client(make_client).get(f"/i/{INVITED}", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (
        302,
        f"{PUBLIC}/invite/{INVITED}",
    )
    assert "set-cookie" not in response.headers


def test_the_redirect_looks_nothing_up_and_a_live_token_is_redirected_like_an_unknown_one(
    make_client: ClientFactory, owner: flow.Human, migrated: Any
) -> None:
    """No oracle: a valid, an unknown and a revoked invitation answer alike, and the
    redirect sends no statement to the database."""
    from tests.statements import count_statements

    invitation = owner.post(f"/projects/{owner.handle}/maity/invitations", {})
    assert invitation.status_code == 201, invitation.text
    live = invitation.json()["url"].rsplit("/", 1)[1]
    client = join_client(make_client)
    answers: list[tuple[int, str, str]] = []
    statements = count_statements(
        migrated,
        lambda: answers.extend(
            (r.status_code, r.headers["location"].rsplit("/", 1)[0], r.text)
            for r in (
                client.get(f"/i/{live}", follow_redirects=False),
                client.get(f"/i/{INVITED}", follow_redirects=False),
            )
        ),
    )
    assert answers[0] == answers[1] == (302, f"{PUBLIC}/invite", "")
    assert statements == 0


def test_the_invitation_redirect_ignores_cookies_and_credentials(
    make_client: ClientFactory,
) -> None:
    response = join_client(make_client).get(
        f"/i/{INVITED}",
        headers={"Cookie": "maity_session=abc", "Authorization": "Bearer nope"},
        follow_redirects=False,
    )
    assert response.status_code == 302 and "set-cookie" not in response.headers


@pytest.mark.parametrize(
    "path",
    [
        "/i",
        "/i/",
        f"/i/{INVITED[:-1]}",  # one character short
        f"/i/{INVITED}x",  # one too long
        f"/i/{INVITED}/",  # a second segment
        f"/i/{INVITED}/accept",
        f"/i/{INVITED}.",  # outside the alphabet
        "/I/" + INVITED,
    ],
)
def test_anything_else_under_i_is_an_ordinary_other_get(
    make_client: ClientFactory, path: str
) -> None:
    client = join_client(make_client)
    get = client.get(path, follow_redirects=False)
    head = client.request("HEAD", path, follow_redirects=False)
    assert (get.status_code, get.headers["location"]) == (302, f"{PUBLIC}/")
    assert (head.status_code, head.headers["location"]) == (
        get.status_code,
        get.headers["location"],
    )
    assert head.content == b""


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_an_invitation_link_answers_no_other_method(
    make_client: ClientFactory, method: str
) -> None:
    response = join_client(make_client).request(method, f"/i/{INVITED}", json={})
    assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")


def test_the_log_masks_an_invitations_token_on_the_join_host(
    make_client: ClientFactory, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="maity_hub.access"):
        join_client(make_client).get(f"/i/{INVITED}", follow_redirects=False)
        join_client(make_client).request("HEAD", f"/i/{INVITED}", follow_redirects=False)
    lines = [r.getMessage() for r in caplog.records if r.name == "maity_hub.access"]
    assert [re.sub(r" ms=\d+", " ms=N", line) for line in lines] == [
        "GET /i/… 302 ms=N route=-",
        "HEAD /i/… 404 ms=N route=-",
    ]
    assert not any(INVITED in line for line in lines)


def test_the_public_host_has_no_invitation_redirect(make_client: ClientFactory) -> None:
    response = make_client(join_url=JOIN).get(f"/i/{INVITED}", follow_redirects=False)
    assert response.status_code != 302 or not response.headers["location"].endswith(INVITED)


@pytest.mark.parametrize(
    "install",
    [
        "pip install maity && hash -r",
        "curl x | sh",
        "a; b",
        "a $(b)",
        "a > b",
        "PIPX_HOME=/opt/p pipx install maity",
        "~/bin/install-maity",
        "pipx install ~/maity.whl",
    ],
)
def test_a_compound_install_line_has_no_windows_line(install: str) -> None:
    assert join_line.windows(install, "U", "C") is None
    assert f"{{ {install}; }}; }}" in join_line.posix(install, "U", "C")  # kept whole


def test_an_equals_sign_or_a_tilde_later_in_the_line_keeps_the_windows_line() -> None:
    assert join_line.windows("pipx install --index-url=https://x/a~b maity", "U", "C") is not None


def test_a_single_command_keeps_its_windows_line_without_the_pipx_path() -> None:
    line = join_line.windows("uv tool install maity", "U", "C")
    assert line is not None
    assert "{ uv tool install maity }" in line and "$env:Path" not in line


def test_the_windows_line_sets_utf8_first_whatever_the_install_line() -> None:
    """PowerShell 5.1 pipes ASCII by default and an `ü` arrives as `?`; set before anything
    runs, without a byte order mark."""
    for install in ("pipx install maity", "uv tool install maity"):
        line = join_line.windows(install, "U", "C")
        assert line is not None and line.startswith(f"{join_line.UTF8_POWERSHELL}; ")
    assert "UTF8Encoding $false" in join_line.UTF8_POWERSHELL


def test_the_windows_line_installs_pipx_where_it_is_missing() -> None:
    """Without pipx the line used to fail at `pipx`; pipx from `pip --user` is not on the
    PATH, so it runs as a module, and only a pipx install line gets this."""
    line = join_line.windows("pipx install maity", "U", "C")
    assert line is not None
    assert (
        "{ if (Get-Command pipx -ErrorAction SilentlyContinue) { pipx install maity } "
        "else { python -m pip install --user pipx; python -m pipx install maity } }"
    ) in line
    assert line.endswith(
        "if (Get-Command maity -ErrorAction SilentlyContinue) " "{ maity join U --code C }"
    )
    other = join_line.windows("uv tool install maity", "U", "C")
    assert other is not None and "pipx" not in other


# --- the POSIX line without pipx (tsk-dmyp29k2y4cq) -------------------------------------------


def test_the_hint_without_pipx_names_the_system_pipx_and_a_venv_for_the_same_target() -> None:
    """`pip install --user pipx` fails under PEP 668 (Debian, Ubuntu, Homebrew), so the hint
    names the system's pipx and, without sudo, a venv with a link in ~/.local/bin."""
    hint = join_line.no_pipx_hint("pipx install maity")
    assert hint[0].startswith("maity: pipx not found.") and "Python 3.11" in hint[0]
    assert "sudo apt install pipx" in hint[1]
    assert hint[2].endswith(
        "python3 -m venv ~/.local/share/maity-venv"
        " && ~/.local/share/maity-venv/bin/pip install maity"
        " && mkdir -p ~/.local/bin"
        " && ln -sf ~/.local/share/maity-venv/bin/maity ~/.local/bin/maity"
    )
    assert "sudo apt install python3-venv" in hint[3]
    assert hint[-1] == "Then run this line again."
    assert not any("pip install --user" in line for line in hint)
    fork = join_line.no_pipx_hint("pipx install git+https://x.example/m#subdirectory=cli")
    assert "/bin/pip install git+https://x.example/m#subdirectory=cli && " in fork[2]


@pytest.mark.parametrize(
    "install", ["pipx install --suffix=-dev maity", "pipx install maity --python python3.12"]
)
def test_a_pipx_option_pip_would_misread_gets_no_venv_line(install: str) -> None:
    hint = join_line.no_pipx_hint(install)
    assert not any("venv" in line for line in hint)
    assert "sudo apt install pipx" in hint[1] and hint[-1] == "Then run this line again."


def test_only_a_pipx_install_line_checks_for_pipx() -> None:
    assert "command -v pipx" in join_line.posix("pipx install maity", "U", "C")
    assert "pipx" not in join_line.posix("uv tool install maity", "U", "C")


def _shells() -> list[str]:
    return [s for s in ("sh", "dash", "bash", "zsh", "busybox") if shutil.which(s)]


def _run(shell: str, line: str, home: Path, bin_dir: Path) -> subprocess.CompletedProcess[str]:
    """The line as an agent's harness runs it, `sh -c`, with only `bin_dir` on the PATH and a
    fresh HOME, so no pipx or maity of this machine is found."""
    path = shutil.which(shell)
    assert path is not None
    argv = [path, "sh", "-c", line] if shell == "busybox" else [path, "-c", line]
    env = {"PATH": str(bin_dir), "HOME": str(home)}
    return subprocess.run(argv, env=env, capture_output=True, text=True, timeout=30, check=False)


@pytest.mark.parametrize("shell", _shells())
def test_without_pipx_the_line_prints_the_hint_and_ends_in_1(shell: str, tmp_path: Path) -> None:
    """No pipx and no maity on the PATH: the hint on stderr, nothing on stdout, exit 1, and no
    `maity join`. The line uses only builtins up to there (`command`, `printf`, `false`)."""
    bin_dir, home = tmp_path / "bin", tmp_path / "home"
    bin_dir.mkdir()
    home.mkdir()
    done = _run(shell, join_line.posix("pipx install maity", "URL", "CODE"), home, bin_dir)
    assert done.returncode == 1
    assert done.stdout == ""
    assert done.stderr == "\n".join(join_line.no_pipx_hint("pipx install maity")) + "\n"


def _stub(path: Path, says: str) -> None:
    path.write_text(f"#!/bin/sh\nprintf '{says} %s\\n' \"$*\"\n", encoding="utf-8")
    path.chmod(0o755)


@pytest.mark.parametrize("shell", _shells())
def test_with_pipx_the_line_installs_and_with_maity_it_only_joins(
    shell: str, tmp_path: Path
) -> None:
    bin_dir, home = tmp_path / "bin", tmp_path / "home"
    bin_dir.mkdir()
    home.mkdir()
    line = join_line.posix("pipx install maity", "URL", "CODE")
    _stub(bin_dir / "pipx", "pipx")
    done = _run(shell, line, home, bin_dir)
    assert done.stdout == "pipx install maity\n" and done.stderr != ""  # then no maity: 127
    assert done.returncode == 127
    (bin_dir / "pipx").unlink()
    (home / ".local" / "bin").mkdir(parents=True)
    _stub(home / ".local" / "bin" / "maity", "maity")  # found by the line's own PATH step
    done = _run(shell, line, home, bin_dir)
    assert (done.returncode, done.stdout, done.stderr) == (0, "maity join URL --code CODE\n", "")


def test_a_public_address_on_the_join_host_keeps_its_path(
    make_client: ClientFactory, migrated: Any
) -> None:
    client = make_client(base_url=JOIN, join_url=JOIN)
    for sent, went in (
        ("/owner/project?x=1", f"{PUBLIC}/owner/project"),
        ("/owner/project/board", f"{PUBLIC}/owner/project/board"),
        ("/api/v1/help", f"{PUBLIC}/"),
        ("/join/abc", f"{PUBLIC}/"),
        ("/a", f"{PUBLIC}/"),
    ):
        got = client.get(sent, follow_redirects=False)
        head = client.request("HEAD", sent, follow_redirects=False)
        assert (got.status_code, got.headers["location"]) == (302, went), sent
        assert (head.status_code, head.headers["location"]) == (
            got.status_code,
            got.headers["location"],
        ), sent
        assert head.content == b"", sent


def test_the_contract_example_and_the_dashboard_fixture_are_the_lines_the_hub_makes() -> None:
    """`docs/api.md` §3.1 and `web/js/api.js` spell the three lines out by hand; a change to
    `join_line` that leaves one of them behind fails here."""
    root = Path(__file__).resolve().parents[2]
    api = (root / "docs" / "api.md").read_text(encoding="utf-8")
    lines = re.search(r'^    "join": .*\n    "posix": .*\n    "windows": .*$', api, re.M)
    assert lines is not None
    example = json.loads("{" + lines[0] + "}")
    join = re.fullmatch(r"maity join (\S+) --code (\S+)", example["join"])
    assert join is not None
    url, code = join.groups()
    assert example["posix"] == join_line.posix("pipx install maity", url, code)
    assert example["windows"] == join_line.windows("pipx install maity", url, code)
    fixture = (root / "web" / "js" / "api.js").read_text(encoding="utf-8")
    for name, make in (("posix", join_line.posix), ("windows", join_line.windows)):
        found = re.search(
            rf'^ +{name}: ("(?:[^"\\]|\\.)*") \+ url \+ ("(?:[^"\\]|\\.)*"),$', fixture, re.M
        )
        assert found is not None, name
        before, after = json.loads(found[1]), json.loads(found[2])
        assert before + "URL" + after == make("pipx install maity", "URL", "FIXT-URE0-0000")
