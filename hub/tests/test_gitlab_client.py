"""docs/api.md §17.4.1, §11.1: the hub's GitLab reader against a fake GitLab.

The fake answers through `outbound`'s two seams (name resolution and the connection) with
canned HTTP answers in order, and keeps every request it was sent, so a test sees which
host, address, path and headers a read used.
"""

from __future__ import annotations

import gzip
import io
import ipaddress
import json
import time
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from maity_hub import config, forge, gitlab, outbound, probe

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


@pytest.mark.parametrize(
    "hosts", [(), config.parse_forge_hosts(""), config.parse_forge_hosts("  ")]
)
def test_an_empty_list_reads_no_gitlab_not_even_gitlab_com(
    lab: FakeGitLab, hosts: tuple[tuple[str, str], ...]
) -> None:
    """`MAITY_FORGE_HOSTS` set and empty is an empty list (§16.14): not even `gitlab.com`."""
    with pytest.raises(forge.NotCoveredError):
        gitlab.GitLab("gitlab.com", PATH, TOKEN, hosts)


def test_the_default_list_reads_gitlab_com_on_a_global_address(lab: FakeGitLab) -> None:
    """Unset, `MAITY_FORGE_HOSTS` is `gitlab.com=gitlab` (§16.14): the client takes it."""
    lab.answers.append(project())
    assert gitlab.GitLab("gitlab.com", PATH, TOKEN, config.Settings.forge_hosts).project()
    assert lab.connected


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


def test_a_host_that_folds_into_a_listed_one_is_not_listed(lab: FakeGitLab) -> None:
    """`str.lower()` folds the Kelvin sign (U+212A) into an ASCII `k`: the host is taken as
    ASCII first, so `gitlab.\\u212ait.example` never becomes the listed `gitlab.kit.example`."""
    kelvin = "gitlab." + chr(0x212A) + "it.example"
    assert kelvin.lower() == "gitlab.kit.example"  # the fold the check guards against
    with pytest.raises(forge.NotCoveredError) as refused:
        gitlab.GitLab(kelvin, PATH, TOKEN, (("gitlab.kit.example", "gitlab"),))
    assert refused.value.reason == "host_not_listed"
    assert lab.connected == []


def test_an_upper_case_listed_host_is_read_as_the_same_host(lab: FakeGitLab) -> None:
    lab.answers += [project()]
    assert gitlab.GitLab("GitLab.Example.Org", PATH, TOKEN, HOSTS).project()["id"] == 7
    assert lab.connected[0][0] == "gitlab.example.org"


@pytest.mark.parametrize("host", ["gitlab.com", "GITLAB.COM", "GitLab.com"])
def test_gitlab_com_is_no_operator_host_however_it_is_written(host: str) -> None:
    assert not gitlab.operator_host(host)


@pytest.mark.parametrize("token", ["", "   "])
def test_an_empty_token_is_no_grant_and_nothing_is_sent(lab: FakeGitLab, token: str) -> None:
    with pytest.raises(forge.NotCoveredError) as refused:
        gitlab.GitLab("gitlab.example.org", PATH, token, HOSTS)
    assert refused.value.reason == "no_grant"
    assert lab.connected == []


def test_a_bare_dash_segment_is_no_projects_path(lab: FakeGitLab) -> None:
    with pytest.raises(forge.InvalidRepositoryError):
        gitlab.GitLab("gitlab.example.org", "acme/-/tree/main", TOKEN, HOSTS)


@pytest.mark.parametrize("ref", ["", ".", ".."])
def test_a_ref_that_cannot_be_one_is_never_sent(lab: FakeGitLab, ref: str) -> None:
    """An empty ref would read the list, `.` and `..` another resource once a proxy or
    GitLab removes the dot segment: none of them is sent, with the token or without."""
    reader = client()
    assert reader.branch(ref) is None
    assert reader.tag(ref) is None
    assert reader.commit(ref) is None
    assert reader.statuses(ref) == ([], True)
    assert lab.connected == []


def test_a_ref_with_dots_inside_is_sent_whole(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body={"name": "release/1..2"})]
    client().tag("release/1..2")
    assert "/repository/tags/release%2F1..2 " in lab.requests()[1]


def test_a_commit_is_read_by_its_sha(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body={"id": "abc123"})]
    assert client().commit("abc123") == {"id": "abc123"}
    assert lab.requests()[1] == (
        "GET /api/v4/projects/acme%2Ftools%2Fwidget/repository/commits/abc123 HTTP/1.1"
    )


def test_a_deployment_is_read_by_its_id(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body={"id": 12, "status": "success"})]
    assert client().deployment(12) == {"id": 12, "status": "success"}
    assert lab.requests()[1] == "GET /api/v4/projects/acme%2Ftools%2Fwidget/deployments/12 HTTP/1.1"


def test_a_deployment_gitlab_does_not_know_is_none(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(404)]
    assert client().deployment(12) is None


def test_merged_requests_take_a_time_with_a_zone_and_send_it_in_utc(lab: FakeGitLab) -> None:
    with pytest.raises(ValueError):
        client().merged_requests("main", datetime(2026, 12, 11, 10, 0))
    lab.answers += [project(), answer(body=[], headers={"X-Next-Page": ""})]
    vienna = timezone(timedelta(hours=1))
    client().merged_requests("main", datetime(2026, 12, 11, 11, 0, tzinfo=vienna))
    assert "updated_after=2026-12-11T10%3A00%3A00%2B00%3A00" in lab.requests()[1]


@pytest.mark.parametrize("page", [0, -1])
def test_merged_requests_count_pages_from_one(lab: FakeGitLab, page: int) -> None:
    with pytest.raises(ValueError):
        client().merged_requests("main", datetime(2026, 12, 11, tzinfo=UTC), page)
    assert lab.connected == []


def test_a_moved_path_with_characters_that_fold_into_the_stored_one_is_moved(
    lab: FakeGitLab,
) -> None:
    folded = "acme/" + chr(0x212A) + "its/widget"  # KELVIN SIGN
    assert folded.lower() == "acme/kits/widget"
    lab.answers += [project(path=folded)]
    with pytest.raises(forge.NotCoveredError) as refused:
        client(path="acme/kits/widget").project()
    assert refused.value.reason == "repository_moved"


def test_the_token_is_never_in_the_clients_repr() -> None:
    assert TOKEN not in repr(client())


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_no_redirect_is_followed_not_even_on_the_same_host(lab: FakeGitLab, status: int) -> None:
    lab.answers += [answer(status, headers={"Location": "/api/v4/projects/acme%2Fnew"})]
    with pytest.raises(forge.NotCoveredError) as refused:
        client().project()
    assert refused.value.reason == "repository_moved"
    assert len(lab.connected) == 1


@pytest.mark.parametrize(
    "headers",
    [
        {"Location": "https://evil.example.net/x"},  # another host: an SSO page, say
        {"Location": "http://gitlab.example.org/x"},  # a downgrade
        {"Location": "https://gitlab.example.org:8443/x"},  # another port
        {},  # no Location at all
    ],
)
def test_a_redirect_elsewhere_is_gitlab_not_answering_and_sends_nothing_there(
    lab: FakeGitLab, headers: dict[str, str]
) -> None:
    """Only a redirect to `https` on the same host, on a project read, is a moved project."""
    lab.answers += [answer(302, headers=headers)]
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        client().project()
    assert not isinstance(refused.value, forge.NotCoveredError)
    assert [host for host, _ in lab.connected] == ["gitlab.example.org"]


def test_a_redirect_on_the_token_read_is_never_a_moved_project(lab: FakeGitLab) -> None:
    """A sign-in page or a path prefix in front of the token's own read is GitLab not
    answering: no project is read there."""
    lab.answers += [answer(302, headers={"Location": "/users/sign_in"})]
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        client().token_self()
    assert not isinstance(refused.value, forge.NotCoveredError)
    assert len(lab.connected) == 1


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


@pytest.mark.parametrize(
    "hosts",
    [
        HOSTS,
        config.parse_forge_hosts("gitlab.com=gitlab"),  # listed by name
        config.Settings.forge_hosts,  # the default while MAITY_FORGE_HOSTS is unset
        config.parse_forge_hosts(config.DEFAULT_FORGE_HOSTS),
    ],
    ids=["mixed", "by-name", "settings-default", "default-parsed"],
)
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
    assert "/repository/commits/abc123/statuses?per_page=100&page=2 " in lab.requests()[2]


def test_statuses_ask_for_the_latest_per_job_so_a_retried_job_counts_by_its_last_run(
    lab: FakeGitLab,
) -> None:
    """GitLab answers the latest status of each job unless asked for `all`; a retried job's
    failed first run would otherwise stand beside its green retry (docs/api.md §17.4.1)."""
    lab.answers += [project(), answer(body=[{"name": "test", "status": "success"}],
                                      headers={"X-Next-Page": ""})]  # fmt: skip
    found, complete = client().statuses("abc")
    assert found == [{"name": "test", "status": "success"}] and complete
    assert "all=" not in lab.requests()[1]


def test_statuses_stop_after_the_last_page_the_hub_reads(lab: FakeGitLab) -> None:
    lab.answers += [project()] + [
        answer(body=[{"name": str(n)}], headers={"X-Next-Page": str(n + 1)})
        for n in range(1, gitlab.MAX_PAGES + 1)
    ]
    found, complete = client().statuses("abc")
    assert len(found) == gitlab.MAX_PAGES
    assert not complete


@pytest.mark.parametrize(
    "following",
    [
        None,
        "1",
        "3",
        "0",
        "-2",
        "two",
        chr(0xB2),  # SUPERSCRIPT TWO
        "\xb2",
        chr(0xFF12),  # FULLWIDTH DIGIT TWO
        "2.0",
        "99999999999999999999",
        "9" * 5000,
    ],
)
def test_a_next_page_that_is_missing_repeats_skips_or_is_no_number_is_no_answer(
    lab: FakeGitLab, following: str | None
) -> None:
    """Only an empty `X-Next-Page` ends a list: anything else that is not the page after
    this one fails closed, never a partial list that passes for complete."""
    headers = {} if following is None else {"X-Next-Page": following}
    lab.answers += [project(), answer(body=[{"name": "a"}], headers=headers)]
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        client().statuses("abc")
    assert not isinstance(refused.value, forge.NotCoveredError)


# NO-BREAK SPACE, EM SPACE and IDEOGRAPHIC SPACE, written by code point.
@pytest.mark.parametrize(
    "following",
    [chr(0xA0), chr(0x2003), "2" + chr(0xA0), chr(0xA0) + "2", chr(0x3000) + "2"],
)
def test_white_space_outside_ascii_neither_ends_a_list_nor_pads_a_number(
    lab: FakeGitLab, following: str
) -> None:
    lab.answers += [
        project(),
        answer(body=[{"name": "a"}], headers={"X-Next-Page": following}),
    ]
    with pytest.raises(forge.ForgeUnavailableError):
        client().statuses("abc")


@pytest.mark.parametrize("following", [" ", "\t", " \t "])
def test_http_white_space_alone_ends_a_list(lab: FakeGitLab, following: str) -> None:
    lab.answers += [project(), answer(body=[{"name": "a"}], headers={"X-Next-Page": following})]
    assert client().statuses("abc") == ([{"name": "a"}], True)


def test_a_rate_limit_whose_body_is_refused_still_holds_the_token(lab: FakeGitLab) -> None:
    """A 429 that declares a body over the cap: the body is refused unread, and the head's
    rate limit still holds the token, nothing sent until it lapses."""
    lab.answers += [
        answer(429, body=b"x", headers={"Content-Length": str(gitlab.ANSWER_CAP + 1)}),
    ]
    reader = client()
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        reader.project()
    assert refused.value.rate_limited and refused.value.status == 429
    assert refused.value.retry_at is not None
    with pytest.raises(forge.ForgeUnavailableError) as held:
        reader.project()
    assert held.value.rate_limited
    assert len(lab.connected) == 1
    assert forge._budgets[reader._source].in_flight == 0


def test_a_refused_body_of_an_ordinary_answer_is_no_rate_limit(lab: FakeGitLab) -> None:
    lab.answers += [answer(200, body=b"x", headers={"Content-Length": str(gitlab.ANSWER_CAP + 1)})]
    reader = client()
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        reader.project()
    assert not refused.value.rate_limited
    assert str(refused.value) == "the forge did not answer: too_large"
    assert forge._budgets[reader._source].in_flight == 0


def test_a_404_after_the_first_page_is_no_answer(lab: FakeGitLab) -> None:
    lab.answers += [
        project(),
        answer(body=[{"name": "a"}], headers={"X-Next-Page": "2"}),
        answer(404),
    ]
    with pytest.raises(forge.ForgeUnavailableError):
        client().statuses("abc")


def test_a_commit_gitlab_does_not_know_has_no_statuses(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(404)]
    assert client().statuses("abc") == ([], True)


def test_merged_requests_fail_closed_on_a_bad_next_page_too(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body=[{"iid": 4}], headers={"X-Next-Page": "7"})]
    with pytest.raises(forge.ForgeUnavailableError):
        client().merged_requests("main", datetime(2026, 12, 11, tzinfo=UTC))


@pytest.mark.parametrize("page", [1, 2])
def test_a_merged_list_gitlab_does_not_give_is_no_answer(lab: FakeGitLab, page: int) -> None:
    """A 404 on the list, the first page included, is no empty list (the scan would move its
    cursor past merges it never saw)."""
    lab.answers += [project(), answer(404)]
    with pytest.raises(forge.ForgeUnavailableError):
        client().merged_requests("main", datetime(2026, 12, 11, tzinfo=UTC), page)


def test_merged_requests_end_on_an_empty_next_page(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body=[{"iid": 4}], headers={"X-Next-Page": ""})]
    assert client().merged_requests("main", datetime(2026, 12, 11, tzinfo=UTC)) == (
        [{"iid": 4}],
        None,
    )


def test_merged_requests_ask_for_the_target_since_a_time(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body=[{"iid": 4}], headers={"X-Next-Page": "2"})]
    since = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
    found, following = client().merged_requests("main", since)
    assert found == [{"iid": 4}] and following == 2
    line = lab.requests()[1]
    assert "state=merged" in line and "target_branch=main" in line
    assert "updated_after=2026-12-11T10%3A00%3A00%2B00%3A00" in line
    # Newest update first, as GitHub's scan reads: a merge request updated meanwhile moves to
    # the front and is read twice, never skipped (docs/api.md 17.4).
    assert "order_by=updated_at" in line and "sort=desc" in line


def test_a_merge_requests_diffs_are_read_by_page(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body=[{"new_path": "a"}], headers={"X-Next-Page": "2"})]
    assert client().merge_request_diffs(8) == ([{"new_path": "a"}], 2)
    assert lab.requests()[1] == (
        "GET /api/v4/projects/acme%2Ftools%2Fwidget/merge_requests/8/diffs"
        "?per_page=100&page=1 HTTP/1.1"
    )


def test_diffs_gitlab_does_not_list_are_none_and_a_later_404_no_answer(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(404)]
    assert client().merge_request_diffs(8) is None
    lab.answers += [project(), answer(404)]
    with pytest.raises(forge.ForgeUnavailableError):
        client().merge_request_diffs(8, 2)


def test_a_raw_file_is_its_bytes_at_a_commit(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body=b"## 6. x\n", headers={"Content-Type": "text/plain"})]
    assert client().raw_file("docs/api.md", "c" * 40, 100) == b"## 6. x\n"
    assert lab.requests()[1] == (
        "GET /api/v4/projects/acme%2Ftools%2Fwidget/repository/files/docs%2Fapi.md/raw"
        f"?ref={'c' * 40} HTTP/1.1"
    )
    assert lab.headers(1)["accept"] == "*/*"


def test_a_raw_file_over_the_cap_is_too_large_and_a_missing_one_none(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(body=b"x" * 101)]
    with pytest.raises(gitlab.FileTooLarge):
        client().raw_file("docs/api.md", "c" * 40, 100)
    lab.answers += [project(), answer(body=b"x" * 100)]
    assert client().raw_file("docs/api.md", "c" * 40, 100) == b"x" * 100
    lab.answers += [project(), answer(404)]
    assert client().raw_file("docs/api.md", "c" * 40, 100) is None


def test_an_error_page_over_the_cap_is_no_file_too_large(lab: FakeGitLab) -> None:
    lab.answers += [project(), answer(502, body=b"x" * 101)]
    with pytest.raises(forge.ForgeUnavailableError):
        client().raw_file("docs/api.md", "c" * 40, 100)


@pytest.mark.parametrize(("path", "ref"), [("", "c" * 40), ("docs/api.md", ""), ("..", "c")])
def test_a_raw_file_that_cannot_be_named_sends_nothing(
    lab: FakeGitLab, path: str, ref: str
) -> None:
    assert client().raw_file(path, ref, 100) is None
    assert lab.connected == []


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


def test_the_budget_is_the_hosts_and_the_tokens_never_the_tokens_text() -> None:
    source = client()._source
    assert source == gitlab.budget_source("gitlab.example.org", TOKEN)
    assert TOKEN not in source and len(source) == 64
    assert source != client("gitlab.com")._source  # the same token on another host
    assert source != forge.source_of(TOKEN)  # and never a GitHub source


def test_the_same_token_on_another_host_is_not_held_by_this_ones_limit(lab: FakeGitLab) -> None:
    lab.answers += [answer(429), project()]
    with pytest.raises(forge.ForgeUnavailableError):
        client().project()
    assert client("gitlab.com").project()["id"] == 7


def test_a_bare_429_is_a_rate_limit_that_holds_the_token(lab: FakeGitLab) -> None:
    """A proxy in front of a self-managed GitLab throttles with a 429 and none of GitLab's
    headers: it still holds the token, for the usual wait, and nothing is sent meanwhile."""
    lab.answers += [answer(429)]
    reader = client()
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        reader.project()
    assert refused.value.rate_limited and refused.value.retry_at is not None
    assert reader.retry_at() is not None
    with pytest.raises(forge.ForgeUnavailableError):
        reader.project()
    assert len(lab.connected) == 1


@pytest.mark.parametrize(
    ("headers", "limited"),
    [
        ({"Retry-After": ""}, False),
        ({"Retry-After": "  "}, False),
        ({"RateLimit-Remaining": "5"}, False),
        ({}, False),
        ({"RateLimit-Remaining": " 0 "}, True),
        ({"Retry-After": "30"}, True),
    ],
)
def test_a_403_is_a_rate_limit_only_when_it_says_so(
    lab: FakeGitLab, headers: dict[str, str], limited: bool
) -> None:
    lab.answers += [answer(403, headers=headers)]
    with pytest.raises(forge.ForgeUnavailableError) as refused:
        client().project()
    assert refused.value.rate_limited is limited
    assert refused.value.status == 403


def test_a_read_that_fails_another_way_is_no_longer_in_flight(
    lab: FakeGitLab, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever ends a read, its count in flight is given back: a read that stays counted
    would shrink the token's budget for good."""

    def broken(host: str, address: Any, timeout: float) -> Any:
        raise RuntimeError("a fault of the hub's own")

    monkeypatch.setattr(outbound, "connector", broken)
    reader = client()
    with pytest.raises(RuntimeError):
        reader.project()
    assert forge._budgets[reader._source].in_flight == 0


def test_a_refused_read_is_no_longer_in_flight_either(lab: FakeGitLab) -> None:
    reader = client()
    with pytest.raises(forge.ForgeUnavailableError):
        reader.project()  # the fake's connection fails
    assert forge._budgets[reader._source].in_flight == 0


def test_the_token_self_read_is_on_the_same_host(lab: FakeGitLab) -> None:
    lab.answers += [answer(body={"scopes": ["read_api"], "expires_at": "2027-01-01"})]
    assert client().token_self() == {"scopes": ["read_api"], "expires_at": "2027-01-01"}
    assert lab.requests() == ["GET /api/v4/personal_access_tokens/self HTTP/1.1"]
    assert lab.connected[0][0] == "gitlab.example.org"


def _cut(full: bytes, keep: int) -> bytes:
    """An answer whose body breaks off after `keep` bytes, its declared length unchanged."""
    head, _, body = full.partition(b"\r\n\r\n")
    return head + b"\r\n\r\n" + body[:keep]


@pytest.mark.parametrize(
    ("given", "unanswered"),
    [
        (None, True),  # nothing listens: the host does not answer
        (_cut(project(), 5), True),  # the transfer broke off after the head
        (answer(body=b"{}", headers={"Content-Encoding": "br"}), False),  # a coding not asked
        (answer(body=b"not gzip", headers={"Content-Encoding": "gzip"}), False),  # no stream
        # a whole transfer whose gzip stream lacks its end, or has a second member
        # (mtime=0: the same bytes in every xdist worker)
        (
            answer(
                body=gzip.compress(b"{}" * 500, mtime=0)[:-4],
                headers={"Content-Encoding": "gzip"},
            ),
            False,
        ),
        (
            answer(
                body=gzip.compress(b"{}", mtime=0) + gzip.compress(b"{}", mtime=0),
                headers={"Content-Encoding": "gzip"},
            ),
            False,
        ),
        # a server error whose body does not decode: still the host's server error
        (
            answer(
                503,
                body=gzip.compress(b"{}" * 500, mtime=0)[:-4],
                headers={"Content-Encoding": "gzip"},
            ),
            None,
        ),
    ],
    ids=[
        "no-listener",
        "cut-body",
        "unknown-encoding",
        "bad-gzip",
        "truncated-gzip",
        "two-members",
        "server-error-bad-gzip",
    ],
)
def test_only_a_host_that_gives_no_whole_answer_counts_as_not_answering(
    lab: FakeGitLab, given: bytes | None, unanswered: bool | None
) -> None:
    """A body that cannot be decoded as asked is this answer's own fault: the host answered,
    so the round leaves out only this project, never the host's others. A 5xx keeps its
    status whatever its body, so the round reads the host as down (`unanswered` None: the
    host is down by its status alone)."""
    if given is not None:
        lab.answers.append(given)
    with pytest.raises(forge.ForgeUnavailableError) as raised:
        client().project()
    if unanswered is None:
        assert (raised.value.unanswered, raised.value.status) == (False, 503)
        assert probe._provider_down(raised.value) is True
    else:
        assert raised.value.unanswered is unanswered
        assert probe._provider_down(raised.value) is unanswered
        # A 200 head whose body failed is a failed read, never a refusal with a status.
        assert raised.value.status is None
