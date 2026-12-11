"""docs/api.md §17.4.1, §11.1: the hub's GitLab reader against a fake GitLab.

The fake answers through `outbound`'s two seams (name resolution and the connection) with
canned HTTP answers in order, and keeps every request it was sent, so a test sees which
host, address, path and headers a read used.
"""

from __future__ import annotations

import io
import ipaddress
import json
import time
from datetime import UTC, datetime
from typing import Any

import pytest

from maity_hub import forge, gitlab, outbound

PUBLIC = ipaddress.ip_address("93.184.215.14")
PRIVATE = ipaddress.ip_address("10.1.2.3")
TOKEN = "glpat-secret-token-value"
HOSTS = (("gitlab.com", "gitlab"), ("gitlab.example.org", "gitlab"), ("gitea.example.org", "gitea"))
PATH = "acme/tools/widget"


class FakeSocket:
    def __init__(self, answer: bytes) -> None:
        self.answer = answer
        self.sent = b""

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def makefile(self, mode: str, *args: Any, **kwargs: Any) -> io.BufferedReader:
        return io.BufferedReader(io.BytesIO(self.answer))

    def settimeout(self, value: float | None) -> None:
        pass

    def shutdown(self, how: int) -> None:
        pass

    def close(self) -> None:
        pass


def answer(status: int = 200, body: Any = None, headers: dict[str, str] | None = None) -> bytes:
    data = (
        body if isinstance(body, bytes) else json.dumps(body if body is not None else {}).encode()
    )
    given = {
        "Content-Length": str(len(data)),
        "Content-Type": "application/json",
        **(headers or {}),
    }
    head = [f"HTTP/1.1 {status} X", *(f"{k}: {v}" for k, v in given.items())]
    return ("\r\n".join(head) + "\r\n\r\n").encode() + data


def project(path: str = PATH, visibility: str = "private") -> bytes:
    return answer(body={"id": 7, "path_with_namespace": path, "visibility": visibility})


class FakeGitLab:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.addresses: dict[str, list[Any]] = {}
        self.answers: list[bytes] = []
        self.connected: list[tuple[str, Any]] = []
        self.sockets: list[FakeSocket] = []
        monkeypatch.setattr(outbound, "resolver", self.resolve)
        monkeypatch.setattr(outbound, "connector", self.connect)

    def resolve(self, host: str) -> list[Any]:
        return self.addresses.get(host, [PUBLIC])

    def connect(self, host: str, address: Any, timeout: float) -> FakeSocket:
        self.connected.append((host, address))
        if not self.answers:
            raise ConnectionRefusedError("nothing listens")
        sock = FakeSocket(self.answers.pop(0))
        self.sockets.append(sock)
        return sock

    def requests(self) -> list[str]:
        """The request lines sent, in order."""
        return [s.sent.split(b"\r\n", 1)[0].decode() for s in self.sockets]

    def headers(self, index: int) -> dict[str, str]:
        lines = self.sockets[index].sent.split(b"\r\n\r\n", 1)[0].decode().split("\r\n")[1:]
        return {k.lower(): v.strip() for k, _, v in (line.partition(":") for line in lines)}


@pytest.fixture
def lab(monkeypatch: pytest.MonkeyPatch) -> FakeGitLab:
    return FakeGitLab(monkeypatch)


def client(host: str = "gitlab.example.org", path: str = PATH) -> gitlab.GitLab:
    return gitlab.GitLab(host, path, TOKEN, HOSTS)


# --- which hosts are read -------------------------------------------------------------------


@pytest.mark.parametrize(
    "host", ["gitea.example.org", "gitlab.other.org", "github.com", "10.1.2.3"]
)
def test_a_host_not_listed_as_gitlab_is_refused_before_anything_is_sent(
    lab: FakeGitLab, host: str
) -> None:
    with pytest.raises(forge.NotCoveredError) as refused:
        gitlab.GitLab(host, PATH, TOKEN, HOSTS)
    assert refused.value.reason == "host_not_listed"
    assert lab.connected == []


def test_an_empty_list_reads_no_gitlab_not_even_gitlab_com(lab: FakeGitLab) -> None:
    with pytest.raises(forge.NotCoveredError):
        gitlab.GitLab("gitlab.com", PATH, TOKEN, ())


@pytest.mark.parametrize(
    "path", ["widget", "acme/", "acme//widget", "acme/../widget", "a/b c", "/".join(["g"] * 23)]
)
def test_a_path_that_names_no_project_is_refused(lab: FakeGitLab, path: str) -> None:
    with pytest.raises(forge.InvalidRepositoryError):
        gitlab.GitLab("gitlab.example.org", path, TOKEN, HOSTS)
    assert lab.connected == []


# --- the transport: host, token, redirects --------------------------------------------------


def test_a_read_goes_to_api_v4_of_the_projects_own_host_with_the_token(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body={"iid": 3})]
    assert client().merge_request(3) == {"iid": 3}
    assert lab.requests() == [
        "GET /api/v4/projects/acme%2Ftools%2Fwidget HTTP/1.1",
        "GET /api/v4/projects/acme%2Ftools%2Fwidget/merge_requests/3 HTTP/1.1",
    ]
    assert [host for host, _ in lab.connected] == ["gitlab.example.org"] * 2
    sent = lab.headers(1)
    assert sent["host"] == "gitlab.example.org"
    assert sent["private-token"] == TOKEN
    assert sent["accept-encoding"] == "identity"


def test_the_token_is_never_in_the_clients_repr() -> None:
    assert TOKEN not in repr(client())


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_no_redirect_is_followed_not_even_on_the_same_host(lab: FakeGitLab, status: int) -> None:
    lab.answers += [answer(status, headers={"Location": "/api/v4/projects/acme%2Fnew"})]
    with pytest.raises(forge.NotCoveredError) as refused:
        client().project()
    assert refused.value.reason == "repository_moved"
    assert len(lab.connected) == 1


def test_a_redirect_to_another_host_sends_nothing_there(lab: FakeGitLab) -> None:
    lab.answers += [answer(302, headers={"Location": "https://evil.example.net/x"})]
    with pytest.raises(forge.NotCoveredError):
        client().project()
    assert [host for host, _ in lab.connected] == ["gitlab.example.org"]


def test_a_project_answered_under_another_path_is_moved(lab: FakeGitLab) -> None:
    lab.answers += [project(path="acme/tools/renamed")]
    reader = client()
    with pytest.raises(forge.NotCoveredError) as refused:
        reader.merge_request(1)
    assert refused.value.reason == "repository_moved"
    assert len(lab.connected) == 1  # the merge request is not read


def test_the_path_is_compared_ignoring_case(lab: FakeGitLab) -> None:
    lab.answers += [project(path="Acme/Tools/Widget"), answer(body={"name": "main"})]
    assert client().branch("main") == {"name": "main"}


def test_a_project_the_token_cannot_see_is_no_grant(lab: FakeGitLab) -> None:
    lab.answers += [answer(404, body={"message": "404 Project Not Found"})]
    with pytest.raises(forge.NotCoveredError) as refused:
        client().project()
    assert refused.value.reason == "no_grant"


def test_the_project_is_read_once_per_client(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body={"iid": 1}), answer(body={"name": "v1"})]
    reader = client()
    reader.merge_request(1)
    reader.tag("v1")
    assert len(lab.connected) == 3


def test_refs_are_encoded_whole(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body={})]
    client().branch("feature/a b?c")
    assert lab.requests()[1].startswith(
        "GET /api/v4/projects/acme%2Ftools%2Fwidget/repository/branches/feature%2Fa%20b%3Fc "
    )


# --- addresses (§11.1, §17.4.1) -------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    ["10.1.2.3", "172.16.0.1", "192.168.1.1", "100.64.0.1", "fd12:3456::1", "::ffff:10.0.0.1"],
)
def test_an_operator_named_host_is_read_on_a_private_shared_or_unique_local_address(
    lab: FakeGitLab, address: str
) -> None:
    lab.addresses["gitlab.example.org"] = [ipaddress.ip_address(address)]
    lab.answers += [project()]
    assert client().project()["id"] == 7
    assert lab.connected == [("gitlab.example.org", ipaddress.ip_address(address))]


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "0.0.0.0",
        "169.254.169.254",
        "224.0.0.1",
        "::1",
        "::",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "2002:a01:203::1",
        "64:ff9b::a01:203",
        "192.0.2.1",
        "240.0.0.1",
    ],
)
def test_loopback_unspecified_link_local_and_multicast_stay_refused_for_a_listed_host(
    lab: FakeGitLab, address: str
) -> None:
    lab.addresses["gitlab.example.org"] = [ipaddress.ip_address(address)]
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        client().project()
    assert not isinstance(refused.value, forge.NotCoveredError)
    assert lab.connected == []


@pytest.mark.parametrize("hosts", [HOSTS, (("gitlab.com", "gitlab"),)])
def test_gitlab_com_is_never_read_on_a_private_address_even_listed_by_name(
    lab: FakeGitLab, hosts: tuple[tuple[str, str], ...]
) -> None:
    lab.addresses["gitlab.com"] = [PRIVATE]
    with pytest.raises(forge.ForgeUnavailableError):
        gitlab.GitLab("gitlab.com", PATH, TOKEN, hosts).project()
    assert lab.connected == []


def test_one_private_address_among_public_ones_refuses_gitlab_com(lab: FakeGitLab) -> None:
    lab.addresses["gitlab.com"] = [PUBLIC, PRIVATE]
    with pytest.raises(forge.ForgeUnavailableError):
        client("gitlab.com").project()
    assert lab.connected == []


# --- answers --------------------------------------------------------------------------------


def test_a_404_below_the_project_is_none(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(404)]
    assert client().merge_request(9) is None


@pytest.mark.parametrize("status", [401, 403, 500, 502])
def test_an_error_is_unavailable_with_the_status_and_never_gitlabs_text(
    lab: FakeGitLab, status: int
) -> None:
    lab.answers += [answer(status, body={"message": "secret upstream text"})]
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        client().project()
    assert refused.value.status == status
    assert "secret upstream text" not in str(refused.value)
    assert not refused.value.rate_limited


def test_an_answer_that_is_no_json_is_unavailable(lab: FakeGitLab) -> None:
    lab.answers += [answer(body=b"<html>sign in</html>")]
    with pytest.raises(forge.ForgeUnavailableError):
        client().project()


def test_an_answer_of_the_wrong_shape_is_unavailable(lab: FakeGitLab) -> None:
    lab.answers += [answer(body=[1, 2])]
    with pytest.raises(forge.ForgeUnavailableError):
        client().project()


def test_a_failed_connection_is_unavailable_by_its_code(lab: FakeGitLab) -> None:
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        client().project()  # no answer queued: the fake's connection fails
    assert str(refused.value) == "the forge did not answer: unavailable"
    assert refused.value.status is None


def test_the_visibility_is_gitlabs_word(lab: FakeGitLab) -> None:
    lab.answers += [project(visibility="internal")]
    assert client().visibility() == "internal"


def test_an_unknown_visibility_is_none(lab: FakeGitLab) -> None:
    lab.answers += [project(visibility="secretive")]
    assert client().visibility() is None


# --- lists ----------------------------------------------------------------------------------


def test_statuses_are_read_page_by_page(lab: FakeGitLab) -> None:
    lab.answers += [
        project(),
        answer(body=[{"name": "a"}], headers={"X-Next-Page": "2"}),
        answer(body=[{"name": "b"}], headers={"X-Next-Page": ""}),
    ]
    found, complete = client().statuses("abc123")
    assert [s["name"] for s in found] == ["a", "b"]
    assert complete
    assert "/repository/commits/abc123/statuses?all=true&per_page=100&page=2 " in lab.requests()[2]


def test_statuses_stop_after_the_last_page_the_hub_reads(lab: FakeGitLab) -> None:
    lab.answers += [project()] + [
        answer(body=[{"name": str(n)}], headers={"X-Next-Page": str(n + 1)})
        for n in range(1, gitlab.MAX_PAGES + 1)
    ]
    found, complete = client().statuses("abc")
    assert len(found) == gitlab.MAX_PAGES
    assert not complete


def test_a_next_page_that_goes_back_ends_the_list(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body=[{"name": "a"}], headers={"X-Next-Page": "1"})]
    found, complete = client().statuses("abc")
    assert len(found) == 1 and complete


def test_merged_requests_ask_for_the_target_since_a_time(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body=[{"iid": 4}], headers={"X-Next-Page": "2"})]
    since = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
    found, following = client().merged_requests("main", since)
    assert found == [{"iid": 4}] and following == 2
    line = lab.requests()[1]
    assert "state=merged" in line and "target_branch=main" in line
    assert "updated_after=2026-12-11T10%3A00%3A00%2B00%3A00" in line


# --- the budget (GitLab's RateLimit-* headers) ----------------------------------------------


def test_a_spent_budget_holds_the_token_until_gitlabs_reset(lab: FakeGitLab) -> None:
    reset = int(time.time()) + 600
    lab.answers += [
        answer(
            429,
            headers={
                "RateLimit-Limit": "2000",
                "RateLimit-Remaining": "0",
                "RateLimit-Reset": str(reset),
            },
        )
    ]
    reader = client()
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        reader.project()
    assert refused.value.rate_limited
    assert refused.value.retry_at == datetime.fromtimestamp(reset, UTC)
    with pytest.raises(forge.ForgeUnavailableError) as held:
        client().project()  # nothing is sent while the token's budget is spent
    assert held.value.rate_limited
    assert len(lab.connected) == 1
    assert reader.retry_at() == datetime.fromtimestamp(reset, UTC)


def test_a_low_budget_holds_the_token_before_it_is_spent(lab: FakeGitLab) -> None:
    reset = int(time.time()) + 300
    lab.answers += [
        project(),
        answer(
            body={"iid": 1},
            headers={
                "RateLimit-Limit": "2000",
                "RateLimit-Remaining": "50",
                "RateLimit-Reset": str(reset),
            },
        ),
    ]
    reader = client()
    reader.merge_request(1)
    assert reader.retry_at() == datetime.fromtimestamp(reset, UTC)


def test_a_retry_after_holds_the_token(lab: FakeGitLab) -> None:
    lab.answers += [answer(429, headers={"Retry-After": "120"})]
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        client().project()
    assert refused.value.rate_limited
    assert refused.value.retry_at is not None


def test_the_budget_is_the_tokens_not_the_tokens_text() -> None:
    assert client()._source == forge.source_of(TOKEN)
    assert TOKEN not in client()._source


def test_the_token_self_read_is_on_the_same_host(lab: FakeGitLab) -> None:
    lab.answers += [answer(body={"scopes": ["read_api"], "expires_at": "2027-01-01"})]
    assert client().token_self() == {"scopes": ["read_api"], "expires_at": "2027-01-01"}
    assert lab.requests() == ["GET /api/v4/personal_access_tokens/self HTTP/1.1"]
    assert lab.connected[0][0] == "gitlab.example.org"
