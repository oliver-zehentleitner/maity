"""The load test's own parts that run without k6: the signature in `loadtest/sign.js`, its refusal
of anything not named, and the seed, `maity-hub loadtest seed` (hub/context/replicas.md cac80c88).
"""

from __future__ import annotations

import http.server
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import httpx2 as httpx
import pytest
from sqlalchemy import Engine, select

from maity_hub import cli, paths
from maity_hub import loadtest as seed
from maity_hub import tables as t
from maity_hub.auth import credentials
from maity_hub.auth.passwords import verify_password
from maity_hub.config import Settings
from tests.conftest import ClientFactory

LOADTEST = Path(__file__).resolve().parent.parent / "loadtest"

VERIFIER = "ab" * 32
DRIVER = """
import { createHash, createHmac } from "node:crypto";
import { signedHeaders } from "%s";
const hash = {
  sha256Hex: (text) => createHash("sha256").update(text).digest("hex"),
  hmacHex: (key, text) => createHmac("sha256", Buffer.from(key, "hex")).update(text).digest("hex"),
};
const [method, path, pairs, body] = JSON.parse(process.argv[2]);
const account = { credential_id: "crd", verifier: "%s" };
const made = signedHeaders(account, method, path, pairs, body, 1700000000, "n0nce", hash);
console.log(JSON.stringify(made));
"""


@pytest.mark.parametrize(
    ("method", "pairs", "raw_query", "body"),
    [
        ("GET", [["wait", "55"], ["after", "12"]], b"wait=55&after=12", ""),
        ("POST", [], b"", '{"body":"sent:1 ü"}'),
        ("GET", [["after", "a b/c"]], b"after=a%20b%2Fc", ""),
    ],
)
def test_the_scripts_signature_is_the_one_the_hub_expects(
    tmp_path: Path, method: str, pairs: list[list[str]], raw_query: bytes, body: str
) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node on this machine")
    driver = tmp_path / "driver.mjs"
    driver.write_text(DRIVER % ((LOADTEST / "sign.js").as_uri(), VERIFIER))
    path = "/api/v1/projects/o/s/events"
    made = subprocess.run(
        [node, str(driver), json.dumps([method, path, pairs, body])],
        capture_output=True,
        text=True,
        check=True,
    )
    headers = json.loads(made.stdout)
    canonical = credentials.canonical_string(
        method, path.encode(), raw_query, "1700000000", "n0nce", body.encode()
    )
    assert headers["Maity-Signature"] == credentials.sign(VERIFIER, canonical)


@pytest.mark.parametrize(
    ("public_url", "test_system", "production", "refused"),
    [
        ("https://test.example", "test.example", None, False),
        ("https://TEST.example:8443/", "test.example", None, False),
        ("https://test.example", None, None, True),
        ("https://test.example", "other.example", None, True),
        ("https://test.example", None, "test.example", True),  # not a production name
        ("https://maity.team", None, "maity.team", False),
        ("https://join.maity.team", None, "join.maity.team", False),
        ("https://maity.team", "maity.team", None, True),  # production is only confirmed so
        ("https://join.maity.team", None, "maity.team", True),
        ("https://", "", "", True),
        # Both are lists, as run.js reads the same variables: one setting for seed and run.
        ("https://maity.team", None, "lt.maity.team, maity.team", False),
        ("https://test.example", "a.example,test.example", None, False),
        ("https://maity.team", None, "lt.maity.team,", True),
        ("https://maity.team", None, "maity.team.team", True),
        # A trailing dot is production too: never a test system's name, as run.js refuses it.
        ("https://maity.team.", "maity.team.", None, True),
        ("https://join.maity.team.", "join.maity.team.", None, True),
        ("https://maity.team.", None, "maity.team.", True),
        ("https://test.example.", "test.example.", None, True),
    ],
)
def test_the_seed_runs_only_on_a_hub_named_for_it(
    public_url: str, test_system: str | None, production: str | None, refused: bool
) -> None:
    assert (seed.refusal(public_url, test_system, production) is not None) is refused


@pytest.mark.parametrize(
    ("target", "confirmed", "production", "refused"),
    [
        ("https://test.example", "test.example", "", False),
        ("https://a.example:8443", "b.example,a.example", "", False),
        ("https://TEST.example", "test.example", "", False),
        ("https://test.example.", "test.example", "", True),
        ("https://test.example", "", "", True),
        ("http://:8000", "", "", True),
        ("https://test.example:x@maity.team", "test.example", "", True),
        ("https://test.example/path", "test.example", "", True),
        ("https://test.example#", "test.example", "", True),
        ("https://test.example?", "test.example", "", True),
        ("https://test.example/", "test.example", "", True),
        ("https://MAITY.TEAM", "maity.team", "", True),
        ("https://maity.team.", "maity.team", "", True),
        ("https://maity.team..", "maity.team.", "", True),
        ("https://join.maity.team", "join.maity.team", "", True),
        ("HTTPS://staging.maity.team", "staging.maity.team", "", True),
        ("https://maity.team", "", "maity.team", False),
        ("https://MAITY.team", "", "maity.team", False),
        ("https://join.maity.team", "", "maity.team", True),
        ("https://maity.team.", "", "maity.team", True),
        ("https://test.example", "", "test.example", True),
        ("https://lt.maity.team", "", "maity.team,lt.maity.team", False),
        ("https://lt.maity.team", "", "maity.team", True),
    ],
)
def test_the_script_reaches_only_a_named_system(
    tmp_path: Path, target: str, confirmed: str, production: str, refused: bool
) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node on this machine")
    driver = tmp_path / "driver.mjs"
    module = (LOADTEST / "target.js").as_uri()
    driver.write_text(
        f'import {{ refusal }} from "{module}";\n'
        "console.log(JSON.stringify(refusal(...process.argv.slice(2))));\n"
    )
    made = subprocess.run(
        [node, str(driver), target, confirmed, production],
        capture_output=True,
        text=True,
        check=True,
    )
    assert (json.loads(made.stdout) is not None) is refused


@pytest.mark.parametrize(
    ("targets", "confirmed", "production", "refused"),
    [
        # A test system: each pod by itself, every host named.
        (["https://a.example", "https://b.example"], "a.example,b.example", "", False),
        (["https://a.example", "https://b.example"], "a.example", "", True),
        (["https://a.example", "https://A.example"], "a.example", "", True),  # one pod twice
        (["https://a.example", "https://a.example:443"], "a.example", "", True),  # the same port
        (["http://a.example", "http://a.example:080"], "a.example", "", True),
        (["https://a.example:8001", "https://a.example:8002"], "a.example", "", False),  # forwards
        # Production: one target for each confirmed name, the balancers of the run.
        (["https://maity.team"], "", "maity.team", False),
        (["https://maity.team", "https://lt.maity.team"], "", "maity.team,lt.maity.team", False),
        (["https://maity.team", "https://lt.maity.team"], "", "maity.team", True),
        (["https://maity.team"], "", "maity.team,lt.maity.team", True),  # a name left unused
        (["https://maity.team", "https://maity.team:8443"], "", "maity.team", True),
        # One name twice leaves the other unused, though the counts match.
        (["https://maity.team", "https://maity.team:8443"], "", "maity.team,lt.maity.team", True),
        (["https://maity.team", "https://MAITY.team"], "", "maity.team", True),  # twice
        (["https://maity.team", "https://a.example"], "a.example", "maity.team", True),  # mixed
        ([], "", "", True),
    ],
)
def test_the_script_reaches_production_only_through_its_named_balancers(
    tmp_path: Path, targets: list[str], confirmed: str, production: str, refused: bool
) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node on this machine")
    driver = tmp_path / "driver.mjs"
    module = (LOADTEST / "target.js").as_uri()
    driver.write_text(
        f'import {{ targetsRefusal }} from "{module}";\n'
        "const [targets, ...rest] = process.argv.slice(2);\n"
        "console.log(JSON.stringify(targetsRefusal(JSON.parse(targets), ...rest)));\n"
    )
    made = subprocess.run(
        [node, str(driver), json.dumps(targets), confirmed, production],
        capture_output=True,
        text=True,
        check=True,
    )
    assert (json.loads(made.stdout) is not None) is refused


def test_the_seed_refuses_before_it_connects(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MAITY_DATABASE_URL", "postgresql://u@unreachable.invalid/maity")
    monkeypatch.setenv("MAITY_PUBLIC_URL", "https://maity.team")
    monkeypatch.setenv("LOADTEST_CONFIRMED_TEST_SYSTEM", "maity.team")
    monkeypatch.delenv("LOADTEST_CONFIRMED_PRODUCTION", raising=False)
    out = tmp_path / "accounts.json"
    assert cli.main(["loadtest", "seed", "--humans", "1", "--out", str(out)]) == 2
    assert not out.exists()


def test_the_seed_refuses_a_public_url_it_derived(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, migrated: Engine
) -> None:
    """Without MAITY_PUBLIC_URL the hub derives one from its bind address; that is no name."""
    monkeypatch.setenv("MAITY_DATABASE_URL", migrated.url.render_as_string(hide_password=False))
    monkeypatch.delenv("MAITY_PUBLIC_URL", raising=False)
    monkeypatch.delenv("MAITY_BIND", raising=False)
    derived = urlsplit(Settings.from_env().public_url).hostname
    monkeypatch.setenv("LOADTEST_CONFIRMED_TEST_SYSTEM", str(derived))
    out = tmp_path / "accounts.json"
    assert cli.main(["loadtest", "seed", "--humans", "1", "--out", str(out)]) == 2
    assert not out.exists()


def test_the_seeds_secrets_go_to_a_new_file_only_its_owner_reads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, migrated: Engine
) -> None:
    monkeypatch.setenv("MAITY_DATABASE_URL", migrated.url.render_as_string(hide_password=False))
    monkeypatch.setenv("MAITY_PUBLIC_URL", "https://test.example")
    monkeypatch.setenv("LOADTEST_CONFIRMED_TEST_SYSTEM", "test.example")
    there = tmp_path / "there.json"
    there.write_text("kept")
    assert cli.main(["loadtest", "seed", "--humans", "1", "--out", str(there)]) == 2
    assert there.read_text() == "kept"
    new = tmp_path / "new.json"
    assert cli.main(["loadtest", "seed", "--humans", "2", "--out", str(new)]) == 0
    assert new.stat().st_mode & 0o777 == 0o600
    assert [h["handle"] for h in json.loads(new.read_text())] == ["lt-0", "lt-1"]
    # Reserved for a person, and written anyway: the seed does not ask `handle_reserved`.
    assert paths.handle_reserved("lt-1")
    again = tmp_path / "again.json"
    assert cli.main(["loadtest", "seed", "--humans", "1", "--out", str(again)]) == 0
    assert [h["handle"] for h in json.loads(again.read_text())] == ["lt-2"]


def test_a_seeded_human_has_no_mail_address_and_no_password(migrated: Engine) -> None:
    """Nothing the run does can send a mail, and nobody signs in as a seeded human."""
    one = seed.seed_one(migrated, 0)
    with migrated.connect() as conn:
        human = conn.execute(select(t.human).where(t.human.c.handle == one["handle"])).one()
        address = conn.execute(
            select(t.notification_settings.c.address).where(
                t.notification_settings.c.human_id == human.id
            )
        ).scalar()
    assert address is None
    assert not verify_password("loadtest", human.password_hash)


def signed_call(
    client: Any, who: Any, method: str, route: str, query: str = "", **body: Any
) -> Any:
    """A request signed with a seeded agent's key, as `run.js` signs it."""
    text = json.dumps(body).encode() if body else b""
    stamp, nonce = str(int(time.time())), secrets.token_hex(16)
    canonical = credentials.canonical_string(
        method, route.encode(), query.encode(), stamp, nonce, text
    )
    headers = {
        "Authorization": f"Maity-HMAC {who.credential_id}",
        "Maity-Timestamp": stamp,
        "Maity-Nonce": nonce,
        "Maity-Signature": credentials.sign(who.verifier, canonical),
    }
    if body:
        headers |= {"Content-Type": "application/json", "Idempotency-Key": nonce}
    return client.request(
        method, route + (f"?{query}" if query else ""), content=text, headers=headers
    )


def test_a_seeded_human_makes_the_calls_of_the_scripts(
    make_client: ClientFactory, migrated: Engine
) -> None:
    """Each answer's field that `run.js` reads, on accounts of the seed."""
    one = seed.seed_one(migrated, seed.first_free(migrated))
    other = seed.seed_one(migrated, seed.first_free(migrated))
    assert (one["handle"], other["handle"]) == ("lt-0", "lt-1")
    client = make_client()
    path = f"/api/v1/projects/{one['owner']}/{one['slug']}"
    writer, waiter = (SimpleNamespace(**a, value="") for a in one["agents"])

    def call(who: Any, method: str, route: str, query: str = "", **body: Any) -> Any:
        return signed_call(client, who, method, route, query, **body)

    first = call(waiter, "GET", f"{path}/events", "after=latest")
    assert first.status_code == 200, first.text
    cursor = first.json()["cursor"]
    sent = call(
        writer,
        "POST",
        f"{path}/events",
        kind="message",
        type="notice",
        to=waiter.agent_id,
        body="load sent:1700000000000",
    )
    assert sent.status_code == 201, sent.text
    woken = call(waiter, "GET", f"{path}/events", f"after={cursor}").json()
    assert [i["payload"]["body"] for i in woken["items"]] == ["load sent:1700000000000"]
    assert call(writer, "GET", f"{path}/tasks").status_code == 200

    client.cookies.set("maity_session", one["session"])
    bell = client.get("/api/v1/me/notifications", params={"limit": 0})
    assert bell.status_code == 200 and bell.json()["next_after"]


# --- run.js itself, under node with a stand-in for k6 (tests/k6_stand_in) -------------------------

STAND_IN = Path(__file__).resolve().parent / "k6_stand_in" / "driver.mjs"


def start_script(
    node: str, accounts: Path, url: str, steps: list[dict[str, Any]], **env: str
) -> subprocess.CompletedProcess[str]:
    """run.js's init and then `steps` (driver.mjs) against `url`, as it ended."""
    return subprocess.run(
        [node, str(STAND_IN), str(LOADTEST / "run.js"), json.dumps(steps)],
        capture_output=True,
        text=True,
        timeout=120,
        env={
            "PATH": os.environ.get("PATH", ""),
            "SCENARIO": "mixed",
            "LOADTEST_TARGETS": url,
            "LOADTEST_CONFIRMED_TEST_SYSTEM": urlsplit(url).hostname or "",
            "LOADTEST_ACCOUNTS": str(accounts),
            "LOADTEST_WAIT": "1",
            **env,
        },
    )


def run_script(
    node: str, accounts: Path, url: str, steps: list[dict[str, Any]], **env: str
) -> dict[str, Any]:
    """run.js's init and then `steps` (driver.mjs) against `url`; the driver's result."""
    made = start_script(node, accounts, url, steps, **env)
    assert made.returncode == 0, made.stderr
    result: dict[str, Any] = json.loads(made.stdout.strip().splitlines()[-1])
    return result


@pytest.fixture
def node() -> str:
    found = shutil.which("node")
    if found is None:
        pytest.skip("no node on this machine")
    return found


def test_the_script_holds_one_wait_per_credential_and_paces_by_the_seed(
    node: str, tmp_path: Path
) -> None:
    """A wait of a credential that waits already ends the other as superseded (§8.3): with
    fewer humans than the scale asks for, run.js holds three waits per human, not more, and
    writes and reads at the plan's rate for the waits it holds."""
    accounts = tmp_path / "accounts.json"
    accounts.write_text(json.dumps([{"handle": f"lt-{n}"} for n in range(500)]))
    options = run_script(node, accounts, "https://test.example", [])["options"]
    waits = options["scenarios"]["waits"]
    assert [s["target"] for s in waits["stages"]] == [1500, 1500]  # not 15 000
    assert options["scenarios"]["writes"]["rate"] == 17  # 670/s for 60 000 waits
    assert options["scenarios"]["reads"]["rate"] == 25  # 1000/s for 60 000 waits
    abort = options["thresholds"]["http_req_duration{kind:write}"][1]
    assert abort == {"threshold": "p(95)<1000", "abortOnFail": True, "delayAbortEval": "720s"}

    many = tmp_path / "many.json"
    many.write_text(json.dumps([{"handle": f"lt-{n}"} for n in range(20000)]))
    planned = run_script(node, many, "https://test.example", [])["options"]["scenarios"]
    assert planned["waits"]["stages"][0]["target"] == 15000  # the scale, as before
    assert planned["writes"]["rate"] == 168 and planned["reads"]["rate"] == 250


def test_the_script_refuses_a_run_past_the_credentials_read_limit(
    node: str, tmp_path: Path
) -> None:
    accounts = tmp_path / "accounts.json"
    accounts.write_text(json.dumps([{"handle": "lt-0"}]))
    made = start_script(
        node, accounts, "https://test.example", [], LOADTEST_WAIT="55", LOADTEST_READ_LIMIT="60"
    )
    assert made.returncode != 0 and "reads a minute per credential" in made.stderr


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LOADTEST_WAIT", "0.5"),  # the hub refuses a wait that is not whole seconds
        ("LOADTEST_WAIT", "-1"),
        ("LOADTEST_WAIT", "0"),
        ("LOADTEST_WAIT", "soon"),
        ("LOADTEST_READ_LIMIT", "many"),  # NaN passed the read limit's refusal before
        ("LOADTEST_READ_LIMIT", "0"),
        ("LOADTEST_READ_LIMIT", "-5"),
        ("LOADTEST_READ_LIMIT", "Infinity"),
        ("LOADTEST_SCALE", "0"),
        ("LOADTEST_SCALE", "half"),
        ("LOADTEST_GENERATORS", "0"),
        ("LOADTEST_GENERATORS", "1.5"),
        ("LOADTEST_GENERATOR", "1"),  # of one generator, numbered from 0
        ("LOADTEST_GENERATOR", "-1"),
        ("LOADTEST_RAMP_MINUTES", "-1"),
        ("LOADTEST_RAMP_MINUTES", "ten"),
        ("LOADTEST_HOLD_MINUTES", "0"),
    ],
)
def test_the_script_refuses_an_invalid_setting_in_its_init(
    node: str, tmp_path: Path, name: str, value: str
) -> None:
    """Refused before the first request: the steps would send one."""
    accounts = tmp_path / "accounts.json"
    accounts.write_text(json.dumps([{"handle": f"lt-{n}"} for n in range(500)]))
    made = start_script(node, accounts, "https://test.example", [{"call": "read"}], **{name: value})
    assert made.returncode != 0 and f"{name}={value} is not" in made.stderr, made.stderr


def test_the_script_keeps_a_wait_to_the_hubs_maximum(node: str, tmp_path: Path) -> None:
    accounts = tmp_path / "accounts.json"
    accounts.write_text(json.dumps([{"handle": f"lt-{n}"} for n in range(500)]))
    options = run_script(node, accounts, "https://test.example", [], LOADTEST_WAIT="120")["options"]
    assert options["thresholds"]["http_req_duration{held:yes}"] == ["p(99)<60000"]  # 55 + 5 s


class Answers(http.server.BaseHTTPRequestHandler):
    """A stand-in hub that answers each request with the next of `answers`, the last again:
    a status, or a status and its body (a JSON cursor otherwise)."""

    answers: list[int | tuple[int, bytes]] = []

    def answer(self) -> None:
        given = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        status, body = given if isinstance(given, tuple) else (given, b'{"cursor": 1}')
        self.send_response(status)
        self.send_header("Retry-After", "60")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = answer

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture
def answering() -> Any:
    """`answering(*answers)`: the URL of a stand-in hub answering with them (`Answers`)."""
    servers: list[http.server.ThreadingHTTPServer] = []

    def start(*answers: int | tuple[int, bytes]) -> str:
        handler = type("Answering", (Answers,), {"answers": list(answers)})
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def a_human() -> dict[str, Any]:
    agent = {"credential_id": "crd-1", "verifier": VERIFIER, "agent_id": "agt-1"}
    return {
        "handle": "lt-0",
        "owner": "lt-0",
        "slug": "load",
        "session": "s",
        "agents": [agent, {**agent, "agent_id": "agt-2"}],
    }


def test_a_429_ends_the_run_at_once(node: str, tmp_path: Path, answering: Any) -> None:
    """Every VU that holds a credential would go on sending on it while one sleeps a
    Retry-After, and k6 VUs share no memory: so the first 429 ends the run, and the read after
    it, on the same credential, is never sent."""
    accounts = tmp_path / "accounts.json"
    accounts.write_text(json.dumps([a_human()]))
    url = answering(429)
    began = time.monotonic()
    result = run_script(
        node,
        accounts,
        url,
        [{"call": "waiter", "iteration": 0, "requests": 5}, {"call": "read", "iteration": 0}],
    )
    assert time.monotonic() - began < 30  # not the 60 s of its Retry-After
    assert result["aborted"] and "429" in result["aborted"]
    assert [a["status"] for a in result["answers"]] == [429]
    assert result["metrics"]["rate_limited"] == [1]


def test_the_limits_scenario_counts_its_answers(node: str, tmp_path: Path, answering: Any) -> None:
    """The logins and the replay go through the counters too: a 5xx is a server error and an
    unexpected answer, a 429 of a login is expected and ends nothing."""
    accounts = tmp_path / "accounts.json"
    accounts.write_text(json.dumps([a_human()]))
    logins = run_script(
        node,
        accounts,
        answering(429, 503, 401),
        [{"call": "logins"}, {"call": "logins"}, {"call": "logins"}],
        SCENARIO="limits",
    )
    assert logins["aborted"] is None
    assert [a["status"] for a in logins["answers"]] == [429, 503, 401]
    assert logins["metrics"]["server_errors"] == [1]
    assert logins["metrics"]["unexpected_answers"] == [1]
    assert logins["metrics"]["logins_accepted"] == [1]
    assert logins["metrics"]["rate_limited"] == []

    # The request to replay, once accepted, then its replay against a failing database.
    replay = run_script(
        node, accounts, answering(200, 500), [{"call": "replay", "requests": 2}], SCENARIO="limits"
    )
    assert [a["status"] for a in replay["answers"]] == [200, 500]
    assert replay["metrics"]["server_errors"] == [1]
    assert replay["metrics"]["unexpected_answers"] == [1]
    assert replay["metrics"]["replay_accepted"] == []


EVENTS_GOOD = b'{"cursor": 1, "items": [{"payload": {"body": "hi"}}], "superseded": false}'
BELL_GOOD = b'{"next_after": "n1", "items": [], "superseded": false}'


@pytest.mark.parametrize(
    ("iteration", "good", "bad", "first"),
    [
        (0, EVENTS_GOOD, b"<html>busy</html>", True),
        (0, EVENTS_GOOD, b"<html>busy</html>", False),
        (0, EVENTS_GOOD, b"null", False),
        (0, EVENTS_GOOD, b'{"cursor": 1, "items": [null]}', False),  # threw at the payload
        (0, EVENTS_GOOD, b'{"cursor": 1, "items": {"a": 1}}', False),  # threw at the loop
        (0, EVENTS_GOOD, b'{"cursor": "1", "items": []}', True),
        (0, EVENTS_GOOD, b'{"cursor": "1", "items": []}', False),
        (0, EVENTS_GOOD, b'{"items": []}', False),
        (2, BELL_GOOD, b"<html>busy</html>", True),
        (2, BELL_GOOD, b"[]", False),
        (2, BELL_GOOD, b'{"next_after": null}', True),
        (2, BELL_GOOD, b'{"next_after": null}', False),
        (2, BELL_GOOD, b'{"next_after": 5, "items": [null]}', False),
    ],
)
def test_a_wait_keeps_its_place_past_a_200_it_cannot_read(
    node: str,
    tmp_path: Path,
    answering: Any,
    iteration: int,
    good: bytes,
    bad: bytes,
    first: bool,
) -> None:
    """A waiter that threw would end its iteration, and the next would take another wait's
    key: a 200 without the fields the wait reads, in their shape, is unexpected, and the wait
    goes on in its place. For its first read (`first`) or for a long-poll."""
    accounts = tmp_path / "accounts.json"
    accounts.write_text(json.dumps([a_human()]))
    order = [bad, good, good] if first else [good, bad, good]
    url = answering(*[(200, body) for body in order])
    result = run_script(
        node, accounts, url, [{"call": "waiter", "iteration": iteration, "requests": 3}]
    )
    assert result["aborted"] is None
    assert [a["status"] for a in result["answers"]] == [200, 200, 200]
    polls = [a["query"].count("wait=") for a in result["answers"]]
    assert polls == ([0, 0, 1] if first else [0, 1, 1])  # the bad answer asked again
    assert len({a["path"] for a in result["answers"]}) == 1  # its own key throughout
    assert result["metrics"]["unexpected_answers"] == [1]


def test_the_limits_scenario_needs_no_waits(node: str, tmp_path: Path) -> None:
    """`limits` holds no waits: the read limit of the waits' plan does not refuse it."""
    accounts = tmp_path / "accounts.json"
    accounts.write_text(json.dumps([a_human()]))
    options = run_script(
        node,
        accounts,
        "https://test.example",
        [],
        SCENARIO="limits",
        LOADTEST_READ_LIMIT="60",
    )["options"]
    assert sorted(options["scenarios"]) == ["logins", "replay"]


def test_the_scripts_own_requests_pass_on_a_running_hub(
    node: str, migrated: Engine, tmp_path: Path
) -> None:
    """A tiny run of run.js's waiter, write and read against a hub process, as k6 would send
    them, one at a time: the long-polls of both agents and the bell, a write that wakes the
    addressed agent's wait, and the reads. Every answer is the one the script expects."""
    accounts = tmp_path / "accounts.json"
    humans = [seed.seed_one(migrated, seed.first_free(migrated)) for _ in range(2)]
    accounts.write_text(json.dumps(humans))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    url = f"http://127.0.0.1:{port}"
    log = tmp_path / "hub.log"
    env = {
        **os.environ,
        "MAITY_DATABASE_URL": migrated.url.render_as_string(hide_password=False),
        "MAITY_BIND": f"127.0.0.1:{port}",
        "MAITY_PUBLIC_URL": url,
        "MAITY_ALLOW_PLAIN_HTTP": "1",
        "MAITY_WEB_DIR": "",
        "MAITY_DB_ALLOW_PRIVILEGED": "1",  # the suite's role on PostgreSQL is a superuser
    }
    with log.open("wb") as out:
        process = subprocess.Popen(
            [sys.executable, "-m", "maity_hub", "serve"], env=env, stdout=out, stderr=out
        )
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and process.poll() is None:
            try:
                if httpx.get(f"{url}/api/v1/health", timeout=2).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        else:
            pytest.fail(f"the hub did not come up:\n{log.read_text()[-2000:]}")
        steps = [
            # The addressed agent's wait: its cursor, a wait that times out, and one that a
            # write sent just before it wakes.
            {"call": "waiter", "iteration": 1, "requests": 3, "write_before_wait": 2},
            {"call": "waiter", "iteration": 2, "requests": 3},  # the bell
            {"call": "waiter", "iteration": 0, "requests": 2},  # the writing agent's own wait
            {"call": "read", "iteration": 0},
            {"call": "read", "iteration": 1},
            {"call": "write", "iteration": 1},
        ]
        result = run_script(node, accounts, url, steps)
    finally:
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    answers = result["answers"]
    assert [(a["method"], a["status"]) for a in answers if a["status"] not in (200, 201)] == []
    kinds = [a["tags"].get("kind") for a in answers]
    assert kinds.count("write") == 2 and kinds.count("read") == 2
    held = [a for a in answers if a["tags"].get("held") == "yes"]
    assert len(held) == 2 + 2 + 1  # two event waits, two bell waits, one event wait
    assert any(a["path"].endswith("/me/notifications") for a in held)
    metrics = result["metrics"]
    assert len(metrics.get("wake_up_across_pods", [])) == 1, metrics
    for name in ("unexpected_answers", "server_errors", "rate_limited", "superseded_waits"):
        assert metrics.get(name, []) == [], (name, metrics)
