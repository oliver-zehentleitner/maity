"""`maity glab mr merge` (glabmr): a placed lead's merge of a GitLab merge request, with the
head always sent as the merge call's `sha` (tsk-4tsssng2mzkt).

No test here reaches a network: GitLab is `Forge`, an opener the command gets in place of
`gitlabapi.urllib_opener`, which writes down every request whole. Each test ends with
`Forge.check`: whatever the test was about, no request went to a rebase, none carried a
parameter that merges later, and every merge call was a squash pinned to one full commit id.
The token must be in no output: `run` looks for it in both streams of every call.
"""

from __future__ import annotations

import ast
import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_approvedhead import APPROVED, ON, ROWS, answer
from test_ghpr import (  # noqa: F401 - `placed` is a fixture
    HUB_READS,
    ROLE_READS,
    RULE_OFF,
    SHA,
    hub_reads,
    placed,
    runner_layout,
    walks,
)
from test_gitlabapi import ODD_TOKENS, SPELLINGS

from maity import approvedhead, cli, clonecheck, forgetoken, ghpr, gitlabapi, glabmr, state
from maity import parser as parser_module
from maity import session as session_module
from maity.commands import report

HOST = "gitlab.example.org"
PATH = "group/sub/project"
REPOSITORY = f"{HOST}/{PATH}"
BASE = f"https://{HOST}/api/v4/projects/group%2Fsub%2Fproject"
IID = "2045"
MR_URL = f"{BASE}/merge_requests/{IID}"
MERGE_URL = f"{MR_URL}/merge"
PROJECT_ID = 4711
SQUASHED = "9" * 40
# A token made up for these tests, in no forge's token shape: the command takes a token as
# opaque text. `leaked` looks for its distinctive middle, so a cut or wrapped copy is found too.
TOKEN = "made-up-firstvalueforthesetests-0001"
NEEDLE = "firstvalueforthesetests"
LATER_TOKEN = "made-up-latervalueforthesetests-0002"  # the one the admin replaces it with
LATER_NEEDLE = "latervalueforthesetests"
MERGE = ["glab", "mr", "merge", IID, "--subject", "the subject (tsk-x) (!2045)", "--body", "b"]
NAMED = [*MERGE, "--match-head-commit", SHA]
MESSAGE = "the subject (tsk-x) (!2045)\n\nb"

pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="placements, and the token file's read, are POSIX only"
)


def leaked(*texts: str) -> bool:
    """Whether the token is in any of `texts`. A bool, so a failing assertion shows no text."""
    return any(needle in text for text in texts for needle in (NEEDLE, LATER_NEEDLE))


def project_answer(**fields: Any) -> dict[str, Any]:
    """GitLab's project as the free feature set gives it: no train fields at all."""
    return {
        "id": PROJECT_ID,
        "path_with_namespace": PATH,
        "merge_method": "ff",
        "squash_option": "default_on",
        **fields,
    }


def mr_answer(**fields: Any) -> dict[str, Any]:
    return {
        "iid": int(IID),
        "project_id": PROJECT_ID,
        "target_project_id": PROJECT_ID,
        "state": "opened",
        "draft": False,
        "sha": SHA,
        "detailed_merge_status": "mergeable",
        "title": "A title someone wrote",
        **fields,
    }


def merged_answer(**fields: Any) -> dict[str, Any]:
    return {"iid": int(IID), "state": "merged", "squash_commit_sha": SQUASHED, **fields}


def without(body: dict[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in body.items() if k != key}


class Forge:
    """GitLab as an opener: `project`, `mr` and `merge` answer the three calls, each a JSON
    value (a `200`), a `(status, body)` pair, or an exception to raise. `calls` holds every
    request as it was sent."""

    def __init__(self) -> None:
        self.project: Any = project_answer()
        self.mr: Any = mr_answer()
        self.merge: Any = merged_answer()
        self.calls: list[gitlabapi.Call] = []
        self.tokens = {TOKEN}  # what a call may carry as its token

    def __call__(self, call: gitlabapi.Call, timeout: float) -> gitlabapi.Reply:
        self.calls.append(call)
        assert 0 < timeout <= gitlabapi.CALL_TIMEOUT
        given = self.merge if call.method == "PUT" else (
            self.mr if "/merge_requests/" in call.url else self.project
        )  # fmt: skip
        if isinstance(given, Exception):
            raise given
        if isinstance(given, tuple):
            status, body = given
        else:
            status, body = 200, given
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return gitlabapi.Reply(status, raw)

    def sent(self) -> list[tuple[str, str, Any]]:
        """Every request as (method, URL, the JSON body or None)."""
        return [
            (c.method, c.url, json.loads(c.body) if c.body is not None else None)
            for c in self.calls
        ]

    def merges(self) -> list[dict[str, Any]]:
        return [body for method, _, body in self.sent() if method == "PUT"]

    def check(self) -> None:
        """What holds for every request of every test: this host and project only, the token
        only as the call's Token, no rebase, no parameter that merges later, and a merge call
        that is exactly a squash pinned to a full commit id with a message."""
        one = re.escape(f"https://{HOST}/api/v4/projects/") + r"[A-Za-z0-9._%-]+"
        for call in self.calls:
            assert gitlabapi.NEVER_CALLED not in call.url
            assert call.method in ("GET", "PUT")
            assert call.token.reveal() in self.tokens
            shown = repr(call) + repr(call.headers) + repr(call.body)
            assert not leaked(shown)
            text = (call.body or b"").decode()
            assert not any(name in text or name in call.url for name in gitlabapi.NEVER_SENT)
            if call.method == "GET":
                assert re.fullmatch(one + r"(/merge_requests/[1-9][0-9]*)?", call.url), call.url
                assert call.body is None
                continue
            assert re.fullmatch(one + r"/merge_requests/[1-9][0-9]*/merge", call.url), call.url
            body = json.loads(text)
            assert set(body) == {"sha", "squash", "squash_commit_message"}
            assert body["squash"] is True
            assert isinstance(body["sha"], str) and re.fullmatch(r"[0-9a-f]{40}", body["sha"])
            assert isinstance(body["squash_commit_message"], str) and body["squash_commit_message"]


def no_network() -> gitlabapi.Opener:
    raise AssertionError("the command must not build the real opener in a test")


@pytest.fixture
def glab(
    placed: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> Iterator[dict[str, Any]]:
    """A placed lead on a GitLab project: the runner's records in this placement's own
    directory (`pull_requests` of kind gitlab, the lead record, `forge_token` naming a token
    file), a hub that names the role base manager and a project with `head_approvals` at 0,
    and `Forge` in place of the real opener."""
    where = runner_layout(tmp_path, placed, "plc-0003")
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(where))
    (where / ghpr.PULL_REQUESTS).write_text(f"gitlab\n{REPOSITORY}\n/usr/bin\n")
    state.write_file(where / ghpr.LEAD, "lead\n")
    secrets = tmp_path.resolve() / "runner-secrets"
    secrets.mkdir()
    token_file = secrets / "project.token"
    token_file.write_text(TOKEN + "\n")
    token_file.chmod(0o600)
    record = where / forgetoken.RECORD
    record.write_text(forgetoken.record_text(forgetoken.Source("file", str(token_file))))
    ROLE_READS.clear()

    def manager(*_: Any) -> str:
        ROLE_READS.append("read")
        return "manager"

    monkeypatch.setattr(report, "_hub_role", manager)
    HUB_READS.clear()
    monkeypatch.setattr(report, "_hub_reads", hub_reads(RULE_OFF))
    forge = Forge()
    monkeypatch.setattr(gitlabapi, "urllib_opener", lambda: forge)
    yield {**placed, "forge": forge, "runner_dir": where, "token_file": token_file,
           "token_record": record, "lead_record": where / ghpr.LEAD,
           "pull_requests": where / ghpr.PULL_REQUESTS}  # fmt: skip
    forge.check()


def run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[Any, str, str]:
    """The command's exit code and both streams, which hold no token."""
    code: Any
    try:
        code = cli.main(argv)
    except SystemExit as exc:  # argparse's own refusal
        code = exc.code
    streams = capsys.readouterr()
    assert not leaked(streams.out, streams.err)
    return code, streams.out, streams.err


def refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    """A call refused before the merge call: exit 4 (or argparse's 2), nothing on stdout."""
    code, out, err = run(argv, capsys)
    assert code in (session_module.EXIT_USAGE, session_module.EXIT_REFUSED), (code, err)
    assert out == ""
    return err


def hub_says(monkeypatch: pytest.MonkeyPatch, first: Any, second: Any = None) -> None:
    HUB_READS.clear()
    monkeypatch.setattr(report, "_hub_reads", hub_reads(first, second))


# --- the merge ---------------------------------------------------------------------------------


def test_merge_reads_the_project_and_the_merge_request_then_squashes_the_named_head(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = run(NAMED, capsys)
    assert (code, out, err) == (0, f"merged !{IID} at {SHA} as {SQUASHED}\n", "")
    # The exact requests, in their order: two reads, then the one write.
    assert glab["forge"].sent() == [
        ("GET", BASE, None),
        ("GET", MR_URL, None),
        ("PUT", MERGE_URL, {"sha": SHA, "squash": True, "squash_commit_message": MESSAGE}),
    ]
    assert ROLE_READS == ["read"] and HUB_READS == [()]
    put = glab["forge"].calls[-1]
    assert put.headers == {"Accept": "application/json", "Content-Type": "application/json"}


def test_the_sha_is_sent_in_every_merge_call(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The pin itself: the head the command settled on is the merge call's `sha`."""
    run(NAMED, capsys)
    (merge,) = glab["forge"].merges()
    assert merge[gitlabapi.MERGE_SHA] == SHA


@pytest.mark.parametrize(
    ("path", "encoded"),
    [
        ("g/p", "g%2Fp"),
        ("group/sub/project", "group%2Fsub%2Fproject"),
        ("a/b/c/d/e.f_g-h", "a%2Fb%2Fc%2Fd%2Fe.f_g-h"),
    ],
)
def test_the_projects_path_goes_into_the_url_encoded_as_a_whole(
    glab: dict[str, Any], path: str, encoded: str, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    glab["pull_requests"].write_text(f"gitlab\n{HOST}/{path}\n/usr/bin\n")
    glab["forge"].project = project_answer(path_with_namespace=path)
    code, _, _ = run(NAMED, capsys)
    assert code == 0
    base = f"https://{HOST}/api/v4/projects/{encoded}"
    assert [url for _, url, _ in glab["forge"].sent()] == [
        base, f"{base}/merge_requests/{IID}", f"{base}/merge_requests/{IID}/merge",
    ]  # fmt: skip


@walks
def test_the_squash_message_is_the_subject_and_the_body_without_its_footer_lines(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    body = (
        "Card tsk-x.\n\nSays co-authored-by: in a sentence, which stays.\n"
        "Co-Authored-By: Someone <a@example.org>\n"
        "\U0001f916 Generated with [A Tool](https://example.org/tool)\n"
    )
    (glab["clone"] / "body.md").write_text(body)
    argv = ["glab", "mr", "merge", IID, "--match-head-commit", SHA, "--subject", "s (!2045)",
            "--body-file", "body.md"]  # fmt: skip
    code, _, err = run(argv, capsys)
    assert code == 0 and "left out 2 footer line(s)" in err
    (merge,) = glab["forge"].merges()
    assert merge["squash_commit_message"] == (
        "s (!2045)\n\nCard tsk-x.\n\nSays co-authored-by: in a sentence, which stays."
    )


def test_an_empty_body_leaves_the_subject_alone(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["glab", "mr", "merge", IID, "--match-head-commit", SHA, "--subject", "s", "--body", ""]
    assert run(argv, capsys)[0] == 0
    assert glab["forge"].merges()[0]["squash_commit_message"] == "s"


def test_the_token_file_is_read_at_each_call(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is kept between calls: a token the admin replaced is the next call's, and one
    that is gone refuses the call after."""
    forge: Forge = glab["forge"]
    forge.tokens.add(LATER_TOKEN)
    assert run(NAMED, capsys)[0] == 0
    glab["token_file"].write_text(LATER_TOKEN)  # without a line end, which is taken too
    assert run(NAMED, capsys)[0] == 0
    assert [c.token.reveal() == TOKEN for c in forge.calls] == [True] * 3 + [False] * 3
    assert all(c.token.reveal() == LATER_TOKEN for c in forge.calls[3:])
    glab["token_file"].write_text("")
    err = refused(NAMED, capsys)
    assert "does not hold exactly one line with a token" in err
    assert len(forge.calls) == 6


@pytest.mark.parametrize(
    "commit", ["\x1b[2Jnot a commit", TOKEN, None, 7, SQUASHED[:12], SQUASHED.replace("9", "F")]
)
def test_a_squash_commit_id_that_is_none_is_not_printed(
    glab: dict[str, Any], commit: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """What GitLab names as the squash commit is printed only when it is a full commit id;
    the merge is reported either way, exit 0, and stderr says in fixed words that the answer
    named no commit id maity can show."""
    glab["forge"].merge = merged_answer(squash_commit_sha=commit)
    code, out, err = run(NAMED, capsys)
    assert (code, out, err) == (0, f"merged !{IID} at {SHA}\n", glabmr.NO_COMMIT_ID)
    assert "the merge is made" in err and err.startswith("maity: ") and err.count("\n") == 1


def test_a_merge_answer_without_the_commit_field_says_so_too(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    glab["forge"].merge = without(merged_answer(), "squash_commit_sha")
    assert run(NAMED, capsys) == (0, f"merged !{IID} at {SHA}\n", glabmr.NO_COMMIT_ID)


# --- which head: the seven cases of docs/api.md §13, through the one module ---------------------

CASES = [row for row in ROWS if row[4] != 0]  # case 0 is refused by the command's own check


@pytest.mark.parametrize(
    ("first", "second", "given", "case", "head", "reason", "line"),
    [row[1:] for row in CASES],
    ids=[row[0] for row in CASES],
)
def test_every_answer_of_the_hub_decides_as_for_a_pull_request_and_names_the_merge_request(
    glab: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    first: Any, second: Any, given: str | None, case: int, head: str | None,
    reason: str | None, line: str | None,
) -> None:  # fmt: skip
    """The rows of test_approvedhead.py, each through `maity glab mr merge`: a row that names
    a head merges exactly that head, sent as `sha`; every other row merges nothing, calls
    GitLab for nothing and prints the same line with `!<iid>` where a pull request has `#`."""
    hub_says(monkeypatch, first, second)
    argv = [*MERGE, "--match-head-commit", given] if given is not None else MERGE
    if head is not None:
        glab["forge"].mr = mr_answer(sha=head)
        code, out, _ = run(argv, capsys)
        assert code == 0 and out == f"merged !{IID} at {head} as {SQUASHED}\n"
        assert [m["sha"] for m in glab["forge"].merges()] == [head]
    else:
        assert line is not None
        code, out, err = run(argv, capsys)
        assert code == session_module.EXIT_REFUSED and out == ""
        assert f"not merged: {line.replace('#2045', '!2045')}" in err
        assert "#2045" not in err
        assert glab["forge"].calls == []
    assert HUB_READS == ([(), ("pulls", IID, "approved-head")] if second is not None else [()])


def test_with_the_rule_on_the_approved_head_is_the_sha_sent_without_the_option(
    glab: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hub_says(monkeypatch, ON, answer())
    glab["forge"].mr = mr_answer(sha=APPROVED)
    assert run(MERGE, capsys)[0] == 0
    assert glab["forge"].merges() == [
        {"sha": APPROVED, "squash": True, "squash_commit_message": MESSAGE}
    ]


def test_a_merge_request_that_moved_off_the_approved_head_is_not_merged(
    glab: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hub_says(monkeypatch, ON, answer())
    glab["forge"].mr = mr_answer(sha=SHA)  # a push after the approvals
    err = refused(MERGE, capsys)
    assert f"!{IID}'s head is not {APPROVED}" in err and glab["forge"].merges() == []


def test_without_the_hubs_reads_nothing_is_merged(glab: dict[str, Any]) -> None:
    args = parser_module.build_parser().parse_args(NAMED)
    with pytest.raises(glabmr.Refused, match="needs the project's policy from the hub"):
        glabmr.run(args, lambda *_: "manager", None, glab["forge"])
    assert glab["forge"].calls == []


# --- every check before the merge call ----------------------------------------------------------

UNREACHED = gitlabapi.Unreached("GitLab could not be reached (no connection)")
BEFORE = [
    # the project read
    ("project", (401, {"message": "401 Unauthorized"}), "the forge refused the credential"),
    ("project", (403, {"message": "403 Forbidden"}), "the forge refused the credential"),
    ("project", (404, {"message": "404 Project Not Found"}), "GitLab knows no"),
    ("project", (500, b"oops"), "GitLab answered HTTP 500"),
    ("project", (302, b""), "GitLab answered HTTP 302"),
    ("project", (200, b"<html>"), "is no JSON object"),
    ("project", [project_answer()], "is no JSON object"),
    ("project", UNREACHED, "GitLab could not be reached"),
    ("project", project_answer(path_with_namespace="group/sub/renamed"), "the project moved"),
    ("project", project_answer(path_with_namespace="other/project"), "the project moved"),
    ("project", without(project_answer(), "path_with_namespace"), "the project moved"),
    ("project", project_answer(path_with_namespace=None), "the project moved"),
    ("project", without(project_answer(), "id"), "names no project id"),
    ("project", project_answer(id=True), "names no project id"),
    ("project", project_answer(id="4711"), "names no project id"),
    ("project", project_answer(id=0), "names no project id"),
    ("project", project_answer(merge_method="merge"), "not by fast-forward"),
    ("project", project_answer(merge_method="rebase_merge"), "not by fast-forward"),
    ("project", project_answer(merge_method="later"), "not by fast-forward"),
    ("project", project_answer(merge_method=None), "not by fast-forward"),
    ("project", without(project_answer(), "merge_method"), "not by fast-forward"),
    ("project", project_answer(squash_option="never"), "does not allow squashing"),
    ("project", project_answer(squash_option="later"), "does not allow squashing"),
    ("project", project_answer(squash_option=True), "does not allow squashing"),
    ("project", without(project_answer(), "squash_option"), "does not allow squashing"),
    ("project", project_answer(merge_trains_enabled=True), "a merge train"),
    ("project", project_answer(merge_trains_enabled="false"), "a merge train"),
    ("project", project_answer(merge_trains_enabled=1), "a merge train"),
    # the train field passes as the boolean false only: Python's 0 == False is no pass
    ("project", project_answer(merge_trains_enabled=0), "a merge train"),
    ("project", project_answer(merge_trains_enabled=0.0), "a merge train"),
    ("project", project_answer(merge_trains_enabled=""), "a merge train"),
    ("project", project_answer(merge_trains_enabled=[]), "a merge train"),
    ("project", project_answer(merge_trains_enabled={}), "a merge train"),
    # a number of another JSON type that compares equal in Python is not the value
    ("project", project_answer(id=float(PROJECT_ID)), "names no project id"),
    ("mr", mr_answer(iid=float(IID)), "another merge request"),
    ("mr", mr_answer(iid=True), "another merge request"),
    ("mr", mr_answer(project_id=float(PROJECT_ID)), "not a merge request into this project"),
    ("mr", mr_answer(target_project_id=float(PROJECT_ID)),
     "not a merge request into this project"),
    ("mr", mr_answer(draft=0), "is a draft"),
    ("mr", mr_answer(draft=0.0), "is a draft"),
    ("mr", mr_answer(draft=""), "is a draft"),
    ("mr", mr_answer(draft=[]), "is a draft"),
    ("mr", mr_answer(state=["opened"]), "is not open"),
    ("mr", mr_answer(sha=[SHA]), "read it again"),
    # the merge request read
    ("mr", (401, {}), "the forge refused the credential"),
    ("mr", (403, {}), "the forge refused the credential"),
    ("mr", (404, {"message": "404 Not found"}), "GitLab knows no"),
    ("mr", (502, b""), "GitLab answered HTTP 502"),
    ("mr", (200, b"not json"), "is no JSON object"),
    ("mr", UNREACHED, "GitLab could not be reached"),
    ("mr", mr_answer(iid=2046), "another merge request"),
    ("mr", mr_answer(iid="2045"), "another merge request"),
    ("mr", without(mr_answer(), "iid"), "another merge request"),
    ("mr", mr_answer(project_id=1), "not a merge request into this project"),
    ("mr", mr_answer(target_project_id=1), "not a merge request into this project"),
    ("mr", without(mr_answer(), "target_project_id"), "not a merge request into this project"),
    ("mr", mr_answer(state="merged"), "is not open"),
    ("mr", mr_answer(state="closed"), "is not open"),
    ("mr", mr_answer(state="locked"), "is not open"),
    ("mr", without(mr_answer(), "state"), "is not open"),
    ("mr", mr_answer(draft=True), "is a draft"),
    ("mr", mr_answer(draft=None), "is a draft"),
    ("mr", mr_answer(draft="false"), "is a draft"),
    ("mr", without(mr_answer(), "draft"), "is a draft"),
    ("mr", mr_answer(sha="0" * 40), "read it again"),
    ("mr", mr_answer(sha=SHA[:12]), "read it again"),
    ("mr", mr_answer(sha=None), "read it again"),
    ("mr", without(mr_answer(), "sha"), "read it again"),
    ("mr", mr_answer(detailed_merge_status="need_rebase"), "the target branch has moved"),
    ("mr", mr_answer(detailed_merge_status="ci_must_pass"), "its pipeline has not succeeded"),
    ("mr", mr_answer(detailed_merge_status="discussions_not_resolved"),
     "it has unresolved discussions"),
    ("mr", mr_answer(detailed_merge_status="not_approved"), "GitLab's merge status is"),
    ("mr", mr_answer(detailed_merge_status="checking"), "GitLab's merge status is"),
    ("mr", mr_answer(detailed_merge_status=None), "GitLab's merge status is"),
    ("mr", mr_answer(detailed_merge_status=["mergeable"]), "GitLab's merge status is"),
    ("mr", without(mr_answer(), "detailed_merge_status"), "GitLab's merge status is"),
]  # fmt: skip


@pytest.mark.parametrize(("which", "given", "said"), BEFORE)
def test_a_check_before_the_merge_call_that_does_not_hold_sends_no_merge(
    glab: dict[str, Any], which: str, given: Any, said: str, capsys: pytest.CaptureFixture[str]
) -> None:
    setattr(glab["forge"], which, given)
    err = refused(NAMED, capsys)
    assert said in err and "nothing merged" in err
    sent = glab["forge"].sent()
    assert [method for method, _, _ in sent] == ["GET"] * (1 if which == "project" else 2)


def test_the_three_states_of_the_test_bed_each_have_a_message_of_their_own() -> None:
    assert set(glabmr.NOT_MERGEABLE) == {"need_rebase", "ci_must_pass", "discussions_not_resolved"}
    assert len(set(glabmr.NOT_MERGEABLE.values())) == 3
    assert "never rebases on the server" in glabmr.NOT_MERGEABLE["need_rebase"]


@pytest.mark.parametrize("trains", [{}, {"merge_trains_enabled": None},
                                    {"merge_trains_enabled": False},
                                    {"merge_trains_enabled": None,
                                     "merge_pipelines_enabled": None}])  # fmt: skip
def test_a_project_without_the_train_fields_or_with_them_null_or_false_merges(
    glab: dict[str, Any], trains: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    glab["forge"].project = project_answer(**trains)
    assert run(NAMED, capsys)[0] == 0


@pytest.mark.parametrize("option", gitlabapi.SQUASH_ALLOWED)
def test_each_squash_option_that_allows_a_squash_merges(
    glab: dict[str, Any], option: str, capsys: pytest.CaptureFixture[str]
) -> None:
    glab["forge"].project = project_answer(squash_option=option)
    assert run(NAMED, capsys)[0] == 0


def test_the_recorded_path_and_gitlabs_compare_without_ascii_case(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    glab["forge"].project = project_answer(path_with_namespace="Group/Sub/Project")
    assert run(NAMED, capsys)[0] == 0


def test_what_gitlab_names_is_shown_cleaned_and_cut(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    glab["forge"].mr = mr_answer(detailed_merge_status="\x1b[2J" + "x" * 500 + "\nmerged !1")
    err = refused(NAMED, capsys)
    assert "\x1b" not in err and "\\x1b[2J" in err and "x" * 65 not in err
    assert "\nmerged" not in err


# --- the merge call's answers -------------------------------------------------------------------

AFTER = [
    ((401, {}), "the forge refused the credential", "nothing merged"),
    ((403, {}), "the forge refused the credential", "nothing merged"),
    ((409, {"message": "SHA does not match HEAD of source branch"}), "its head is no longer",
     "nothing merged"),
    ((405, {"message": "405 Method Not Allowed"}), "it cannot be merged now", "nothing merged"),
    ((406, {}), "it cannot be merged now", "nothing merged"),
    ((422, {"message": "Branch cannot be merged"}), "it cannot be merged now", "nothing merged"),
    ((500, b"oops"), "GitLab answered HTTP 500", "read the merge request"),
    ((302, b""), "GitLab answered HTTP 302", "read the merge request"),
    ((200, b"not json"), "without saying it is merged", "may have taken effect"),
    (merged_answer(state="opened"), "without saying it is merged", "may have taken effect"),
    (without(merged_answer(), "state"), "without saying it is merged", "may have taken effect"),
    (merged_answer(state=["merged"]), "without saying it is merged", "may have taken effect"),
    (merged_answer(state=True), "without saying it is merged", "may have taken effect"),
    ([merged_answer()], "without saying it is merged", "may have taken effect"),
    (UNREACHED, "got no answer", "may have taken effect"),
]  # fmt: skip


@pytest.mark.parametrize(("given", "said", "then"), AFTER)
def test_a_merge_call_that_does_not_end_as_a_merge_exits_1_and_says_what_is_known(
    glab: dict[str, Any], given: Any, said: str, then: str, capsys: pytest.CaptureFixture[str]
) -> None:
    glab["forge"].merge = given
    code, out, err = run(NAMED, capsys)
    assert (code, out) == (session_module.EXIT_ERROR, "")
    assert said in err and then in err
    assert "SHA does not match" not in err and "Method Not Allowed" not in err
    assert len(glab["forge"].merges()) == 1  # sent once, never again


# --- the token is in no output ------------------------------------------------------------------


class Echo(Exception):
    """An error whose text quotes the token, as a careless transport's could."""


def escaped(value: Any) -> bytes:
    """`value` as JSON in which every character of every string, keys included, is a unicode
    escape: the same answer to `json.loads`, in bytes that hold none of its text."""
    if isinstance(value, str):
        units = value.encode("utf-16-be", "surrogatepass")
        pairs = [units[n : n + 2] for n in range(0, len(units), 2)]
        return b'"' + b"".join(b"\\u" + pair.hex().encode() for pair in pairs) + b'"'
    if isinstance(value, list):
        return b"[" + b",".join(escaped(item) for item in value) + b"]"
    if isinstance(value, dict):
        fields = [escaped(key) + b":" + escaped(item) for key, item in value.items()]
        return b"{" + b",".join(fields) + b"}"
    return json.dumps(value).encode()


def test_an_escaped_answer_is_the_same_answer_in_other_bytes() -> None:
    answer = mr_answer(state=TOKEN, title='a "title" \\ with / more \U0001f916 and ü\n')
    raw = escaped([answer, {TOKEN: [None, True, 1.5]}])
    assert json.loads(raw) == [answer, {TOKEN: [None, True, 1.5]}]
    assert not leaked(raw.decode()) and b"state" not in raw


def every_refusal(
    glab: dict[str, Any], monkeypatch: pytest.MonkeyPatch, spell: Any = None
) -> list[tuple[str, Any]]:
    """One way into each refusal and failure of the command, as (name, a function that sets
    it up). Each leaves the token in the file, so a leak would have something to show. With
    `spell` (`escaped`), every answer of the forge that is a JSON value is given in the bytes
    `spell` makes of it."""
    forge: Forge = glab["forge"]
    file: Path = glab["token_file"]
    record: Path = glab["token_record"]

    def spelled(given: Any) -> Any:
        if spell is None or isinstance(given, Exception):
            return given
        status, body = given if isinstance(given, tuple) else (200, given)
        return (status, body if isinstance(body, bytes) else spell(body))

    def setter(target: Any, name: str, value: Any) -> Any:
        if target is forge:
            value = spelled(value)
        return lambda: setattr(target, name, value)

    def write(path: Path, text: str) -> Any:
        return lambda: path.write_text(text)

    ways: list[tuple[str, Any]] = [
        (f"{which}: {said} #{n}", setter(forge, which, given))
        for n, (which, given, said) in enumerate(BEFORE)
    ]
    ways += [(f"merge: {said} #{n}", setter(forge, "merge", given))
             for n, (given, said, _) in enumerate(AFTER)]  # fmt: skip
    ways += [
        (f"{which} answers with the token", setter(forge, which, (status, {"message": TOKEN})))
        for which in ("project", "mr", "merge")
        for status in (200, 400, 401, 404, 409, 500)
    ]
    ways += [
        (f"{which} names the token in a field", setter(forge, which, body))
        for which, body in [
            ("project", project_answer(path_with_namespace=TOKEN)),
            ("project", project_answer(merge_method=TOKEN)),
            ("project", project_answer(squash_option=TOKEN)),
            ("mr", mr_answer(state=TOKEN)),
            ("mr", mr_answer(detailed_merge_status=TOKEN)),
            ("mr", mr_answer(sha=TOKEN)),
            ("merge", merged_answer(state=TOKEN)),
        ]
    ]
    ways += [
        (f"{which} is unreached", setter(forge, which, gitlabapi.Unreached("no connection")))
        for which in ("project", "mr", "merge")
    ]
    ways += [
        ("two lines in the file", write(file, f"{TOKEN}\n{TOKEN}\n")),
        ("a space in the token", write(file, f"{TOKEN} {TOKEN}\n")),
        ("a carriage return in the token", write(file, f"{TOKEN}\r{TOKEN}\n")),
        ("a NUL in the token", write(file, f"{TOKEN}\0\n")),
        ("a line before the token", write(file, f"\n{TOKEN}\n")),
        ("a file over the limit", write(file, TOKEN * 400)),
        ("a token that is not ASCII", write(file, f"{TOKEN}ä\n")),
        ("an env record", write(record, "v1\nenv GITLAB_TOKEN\n")),
        ("a later form", write(record, f"v2\nfile {file}\n")),
        ("a record with the token in it", write(record, f"v1\n{TOKEN}\n")),
        ("a record with a relative path", write(record, f"v1\nfile {TOKEN}\n")),
        ("no lead record", lambda: glab["lead_record"].unlink()),
        ("a coder's role", lambda: monkeypatch.setattr(report, "_hub_role", lambda *_: "coder")),
        ("the hub unreached", lambda: monkeypatch.setattr(
            report, "_hub_reads",
            hub_reads(approvedhead.Answer(approvedhead.UNREACHED, detail="timed out")))),
        ("a github record", write(glab["pull_requests"], "github.com/o/n\n/usr/bin\n")),
    ]  # fmt: skip
    return ways


def test_the_token_is_in_no_output_on_any_refusal_or_failure(
    glab: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every way the command ends without a merge, one after another in the same placement,
    with the variable an `env` record names set to the token as well: neither stream of any of
    them holds the token (`run` looks), and none of them ends as a merge. Each way is walked
    twice: with the forge's answers as `json.dumps` writes them, and with every string of
    them, keys included, spelled in unicode escapes."""
    monkeypatch.setenv("GITLAB_TOKEN", TOKEN)
    token_text = glab["token_file"].read_text()
    record_text = glab["token_record"].read_text()
    lead_text = glab["lead_record"].read_bytes()
    pulls_text = glab["pull_requests"].read_text()
    forge: Forge = glab["forge"]
    plain = every_refusal(glab, monkeypatch)
    again = [(f"{name}, escaped", way) for name, way in every_refusal(glab, monkeypatch, escaped)]
    assert len(plain) >= 100 and len(again) == len(plain)
    for name, set_up in plain + again:
        answers = (forge.project, forge.mr, forge.merge)
        set_up()
        code, out, err = run(NAMED, capsys)  # asserts that no stream holds the token
        assert code in (session_module.EXIT_REFUSED, session_module.EXIT_ERROR), name
        assert out == "" and err.startswith("maity: "), name
        forge.project, forge.mr, forge.merge = answers
        glab["token_file"].write_text(token_text)
        glab["token_record"].write_text(record_text)
        glab["lead_record"].write_bytes(lead_text)
        glab["pull_requests"].write_text(pulls_text)
        monkeypatch.setattr(report, "_hub_role", lambda *_: "manager")
        monkeypatch.setattr(report, "_hub_reads", hub_reads(RULE_OFF))


# --- the token is in no output, however the answer spells it -------------------------------------

MARK = "@@ the echo goes here @@"
WORD = "<forge token>"
HEX_TOKEN = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"  # made up, the shape of a commit id
HEX_TOKEN_LONG = HEX_TOKEN + "89abcdef0123456789abcdef"  # the shape of a SHA-256 one


def shows(token: str, *texts: str) -> bool:
    """Whether `token` is in any of `texts`. A bool, so a failing assertion shows no text."""
    return any(token in text for text in texts)


def echoing(
    answer: dict[str, Any], key: str, token: str, how: str, encoding: str = "utf-8"
) -> bytes:
    """`answer` as a body whose `key` is `token`, spelled the `how` way (SPELLINGS)."""
    text = json.dumps({**answer, key: MARK})
    return text.replace(json.dumps(MARK), SPELLINGS[how](token)).encode(encoding)


def with_token(glab: dict[str, Any], token: str) -> None:
    """`token` as the one the placement's token file holds."""
    glab["token_file"].write_text(token + "\n")
    glab["forge"].tokens.add(token)


# Every field of an answer that a message of the command shows or decides by, as (the call,
# its answer, the field, the exit code, what the message says with the word in the value's
# place).
ECHOED = [
    ("project", project_answer(), "path_with_namespace", 4, f"GitLab answers for {WORD}, not"),
    ("project", project_answer(), "merge_method", 4, f"merges by {WORD}, not by fast-forward"),
    ("project", project_answer(), "squash_option", 4, f"squash_option is {WORD};"),
    ("mr", mr_answer(), "state", 4, f"its state is {WORD}"),
    ("mr", mr_answer(), "detailed_merge_status", 4, f"GitLab's merge status is {WORD}"),
    ("mr", mr_answer(), "sha", 4, "read it again"),
    ("merge", merged_answer(), "state", 1, "without saying it is merged"),
]


@pytest.mark.parametrize("how", sorted(SPELLINGS))
@pytest.mark.parametrize("token", ODD_TOKENS)
@pytest.mark.parametrize(("which", "answer", "key", "exit_code", "said"), ECHOED)
def test_a_field_that_spells_the_token_in_any_way_is_shown_without_it(
    glab: dict[str, Any], which: str, answer: dict[str, Any], key: str, exit_code: int,
    said: str, token: str, how: str, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    with_token(glab, token)
    setattr(glab["forge"], which, (200, echoing(answer, key, token, how)))
    code, out, err = run(NAMED, capsys)
    assert not shows(token, out, err)
    assert (code, out) == (exit_code, "") and said in err


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "utf-16-be", "utf-32"])
@pytest.mark.parametrize("how", sorted(SPELLINGS))
def test_an_answer_in_another_encoding_of_json_is_shown_without_the_token(
    glab: dict[str, Any], how: str, encoding: str, capsys: pytest.CaptureFixture[str]
) -> None:
    glab["forge"].mr = (200, echoing(mr_answer(), "state", TOKEN, how, encoding))
    err = refused(NAMED, capsys)
    assert f"its state is {WORD}" in err


@pytest.mark.parametrize("how", sorted(SPELLINGS))
@pytest.mark.parametrize("token", [HEX_TOKEN, HEX_TOKEN_LONG])
def test_a_merge_answer_that_names_the_token_as_the_squash_commit_prints_no_commit(
    glab: dict[str, Any], token: str, how: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The merge is made and said so, exit 0; the commit id of the answer is not usable and
    is not printed, and stderr says that in fixed words."""
    with_token(glab, token)
    glab["forge"].merge = (200, echoing(merged_answer(), "squash_commit_sha", token, how))
    code, out, err = run(NAMED, capsys)
    assert not shows(token, out, err)
    assert (code, out, err) == (0, f"merged !{IID} at {SHA}\n", glabmr.NO_COMMIT_ID)


def test_the_same_letters_in_another_case_are_not_the_token(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    glab["forge"].mr = mr_answer(state=TOKEN.upper()[:40])
    err = refused(NAMED, capsys)
    assert f"its state is {TOKEN.upper()[:40]})" in err and WORD not in err


# A token can hold the very characters a cleaned value is written with: a backslash, `x1b`.
# The forge then names a value with the control character itself, which holds no token until
# it is cleaned for the terminal.
CLEANED = [
    ("made-up\\x1bcleaned-value-0007", "made-up\x1bcleaned-value-0007"),
    ("made-up\\ncleaned-value-0008", "made-up\ncleaned-value-0008"),
    ("made-up\\x00cleaned-value-0009", "made-up\x00cleaned-value-0009"),
    ("made-up\\u200ecleaned-value-0010", "made-up\N{LEFT-TO-RIGHT MARK}cleaned-value-0010"),
    ("made-up\\x9bcleaned-value-0011", "made-up\x9bcleaned-value-0011"),
]


@pytest.mark.parametrize(("token", "value"), CLEANED)
@pytest.mark.parametrize(("which", "answer", "key", "exit_code", "said"), ECHOED[:5])
def test_a_value_that_spells_the_token_only_once_it_is_cleaned_is_shown_without_it(
    glab: dict[str, Any], which: str, answer: dict[str, Any], key: str, exit_code: int,
    said: str, token: str, value: str, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    with_token(glab, token)
    # Every character an escape: as `json.dumps` writes a line end or a character that is not
    # ASCII, the bytes would hold this token's text themselves.
    body = escaped({**answer, key: value})
    assert token.encode() not in body and not shows(token, json.loads(body)[key])
    setattr(glab["forge"], which, (200, body))
    code, out, err = run(NAMED, capsys)
    assert not shows(token, out, err)
    assert (code, out) == (exit_code, "") and said in err


def test_a_message_that_would_hold_the_token_again_is_fixed_words(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """A token that the word in its place and the text after it spell again: nothing of
    GitLab's answer is shown at all."""
    token = ">\\x1b"
    with_token(glab, token)
    glab["forge"].mr = mr_answer(state=">\x1b\x1b")
    code, out, err = run(NAMED, capsys)
    assert not shows(token, out, err)
    assert (code, out) == (session_module.EXIT_REFUSED, "")
    assert "GitLab's answer is not one maity can show; nothing merged" in err
    assert glab["forge"].merges() == []


@pytest.mark.parametrize(("which", "exit_code"), [("project", 4), ("mr", 4), ("merge", 1)])
def test_a_token_of_digits_that_an_answers_status_spells_is_not_printed(
    glab: dict[str, Any], which: str, exit_code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    with_token(glab, "500")
    setattr(glab["forge"], which, (500, b"oops"))
    code, out, err = run(NAMED, capsys)
    assert not shows("500", out, err)
    assert (code, out) == (exit_code, "") and f"GitLab answered HTTP {WORD}" in err


@pytest.mark.parametrize(("which", "exit_code"), [("project", 4), ("mr", 4), ("merge", 1)])
def test_an_error_of_the_transport_that_holds_the_tokens_text_is_shown_without_it(
    glab: dict[str, Any], which: str, exit_code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real opener never puts the token into an Unreached (test_gitlabapi.py); one that
    did would still not get it printed."""
    setattr(glab["forge"], which, gitlabapi.Unreached(f"no connection with {TOKEN}"))
    code, out, err = run(NAMED, capsys)
    assert (code, out) == (exit_code, "") and f"no connection with {WORD}" in err


def test_a_message_is_shown_as_it_is_with_the_word_or_not_at_all() -> None:
    token = forgetoken.Token(">x")
    assert glabmr._tokenless("its state is closed", token, "instead") == "its state is closed"
    assert glabmr._tokenless("its state is >x.", token, "instead") == f"its state is {WORD}."
    assert glabmr._tokenless("its state is >xx", token, "instead") == "instead"
    assert glabmr._tokenless("o", forgetoken.Token("o"), "instead") == "instead"


def test_an_error_of_the_transport_that_quotes_the_token_is_not_passed_on(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """The opener's contract is to raise Unreached in fixed words (test_gitlabapi.py holds the
    real one to it). What the command prints of an Unreached is its text, so the text is all
    that could carry a token: one made from a Token shows the fixed word."""
    token = forgetoken.Token(TOKEN)
    glab["forge"].project = gitlabapi.Unreached(f"no connection with {token} or {token!r}")
    err = refused(NAMED, capsys)
    assert "<forge token>" in err


# --- the gates: the runner's records and the hub's role -----------------------------------------


def test_without_the_lead_record_the_merge_is_refused_before_any_read(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    glab["lead_record"].unlink()
    err = refused(NAMED, capsys)
    assert "grants no lead commands" in err
    assert ROLE_READS == [] and HUB_READS == [] and glab["forge"].calls == []


@pytest.mark.parametrize("role", ["coder", "reviewer", "owner", None, ""])
def test_a_member_the_hub_does_not_name_a_manager_is_refused_before_any_read(
    glab: dict[str, Any], role: Any, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    monkeypatch.setattr(report, "_hub_role", lambda *_: role)
    err = refused(NAMED, capsys)
    assert "the lead commands are for a member whose role is manager" in err
    assert HUB_READS == [] and glab["forge"].calls == []


def test_a_hub_that_does_not_say_the_role_refuses(
    glab: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def down(*_: Any) -> str:
        raise ghpr.Refused("the hub did not say this member's role: cannot reach the hub")

    monkeypatch.setattr(report, "_hub_role", down)
    err = refused(NAMED, capsys)
    assert "the hub did not say this member's role" in err and glab["forge"].calls == []


@pytest.mark.parametrize("layout", ["another placement", "not the runner's layout"])
def test_the_records_count_only_in_this_placements_directory(
    glab: dict[str, Any], tmp_path: Path, layout: str, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """Every record in place, the token source too, but in another placement's directory or
    outside the runner's layout: refused before the role is read."""
    if layout == "another placement":
        where = runner_layout(tmp_path / "other", glab, "plc-0009")
    else:
        where = glab["record"].parent  # `placed`'s own `agent/git`, which the runner never makes
    for name in (ghpr.PULL_REQUESTS, ghpr.LEAD, forgetoken.RECORD):
        (where / name).write_bytes((glab["runner_dir"] / name).read_bytes())
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(where))
    err = refused(NAMED, capsys)
    assert "this placement's directory" in err
    assert ROLE_READS == [] and glab["forge"].calls == []


def test_records_in_the_clone_are_never_read(
    glab: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A placement whose records lie in the clone (the one harness whose maity runs inside
    its sandbox), with every record written there by the session itself: refused."""
    own = glab["clone"] / ".git" / "maity"
    for name in (ghpr.PULL_REQUESTS, ghpr.LEAD, forgetoken.RECORD):
        (own / name).write_bytes((glab["runner_dir"] / name).read_bytes())
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, clonecheck.IN_CLONE)
    err = refused(NAMED, capsys)
    assert "need the runner's own record" in err
    assert ROLE_READS == [] and glab["forge"].calls == []


def test_outside_a_runners_placement_it_refuses(
    glab: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """A lead joined by hand, without a runner: no placement, no records, no merge."""
    for name in ("MAITY_PLACEMENT", "GIT_COMMON_DIR", clonecheck.GIT_PRIVATE_ENV):
        monkeypatch.delenv(name)
    elsewhere = tmp_path / "by-hand"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    err = refused(NAMED, capsys)
    assert "maity glab runs only in a session a runner placed" in err
    assert ROLE_READS == [] and glab["forge"].calls == []


def test_a_github_record_is_refused_naming_the_command_for_it(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    glab["pull_requests"].write_text("github.com/oliver-zehentleitner/maity\n/usr/bin\n")
    err = refused(NAMED, capsys)
    assert "maity glab works on GitLab only" in err and "maity gh pr merge" in err
    assert "(github.com/oliver-zehentleitner/maity) as github" in err
    assert ROLE_READS == [] and glab["forge"].calls == []


@pytest.mark.parametrize(
    ("content", "said"),
    [
        ("", "grants no merge requests"),
        (None, "grants no merge requests"),
        ("gitlab\n", "is not one it writes"),
        (f"github\n{REPOSITORY}\n/usr/bin\n", "is not one it writes"),
        (f"GitLab\n{REPOSITORY}\n/usr/bin\n", "is not one it writes"),
        (f"gitlab\n{REPOSITORY}\n/usr/bin\nmore\n", "is not one it writes"),
        (f"gitlab\n{HOST}:8443/g/p\n/usr/bin\n", "is not one it writes"),
        (f"gitlab\nhttps://{HOST}/g/p\n/usr/bin\n", "is not one it writes"),
        (f"gitlab\n{HOST}/g/../p\n/usr/bin\n", "is not one it writes"),
        (f"gitlab\n{HOST}/onlyone\n/usr/bin\n", "is not one it writes"),
        ("gitlab\n\n/usr/bin\n", "is not one it writes"),
    ],
)
def test_a_pull_requests_record_that_names_no_gitlab_project_is_refused(
    glab: dict[str, Any], content: str | None, said: str, capsys: pytest.CaptureFixture[str]
) -> None:
    if content is None:
        glab["pull_requests"].unlink()
    else:
        glab["pull_requests"].write_text(content)
    err = refused(NAMED, capsys)
    assert said in err and ROLE_READS == [] and glab["forge"].calls == []


# --- the token source ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "said"),
    [
        (None, "names no token source"),
        ("", "names no token source"),
        ("v1\nenv GITLAB_TOKEN\n", "does not read yet"),
        ("v2\nfile /etc/maity/token\n", "has the form v2, which this maity does not know"),
        ("v1\n", "is not one it writes"),
        ("v1\nfile relative/token\n", "is not one it writes"),
        ("v1\nhelper /run/maity/socket\n", "is not one it writes"),
        ("file /etc/maity/token\n", "is not one it writes"),
    ],
)
def test_a_token_source_this_maity_does_not_read_refuses_before_the_hub_and_gitlab_are_asked(
    glab: dict[str, Any], content: str | None, said: str, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    monkeypatch.setenv("GITLAB_TOKEN", TOKEN)  # set, and still not read
    if content is None:
        glab["token_record"].unlink()
    else:
        glab["token_record"].write_text(content)
    err = refused(NAMED, capsys)
    assert said in err
    assert ROLE_READS == ["read"] and HUB_READS == [] and glab["forge"].calls == []


def spoil(file: Path, how: str, tmp_path: Path) -> None:
    file.unlink()
    if how == "missing":
        return
    if how == "a link":
        real = tmp_path / "real.token"
        real.write_text(TOKEN + "\n")
        file.symlink_to(real)
    elif how == "a directory":
        file.mkdir()
    elif how == "a fifo":
        os.mkfifo(file)
    elif how == "unreadable":
        file.write_text(TOKEN + "\n")
        file.chmod(0)


@pytest.mark.parametrize(
    ("how", "said"),
    [
        ("missing", "is not there"),
        ("a link", "cannot be opened (a link in its place, or no file)"),
        ("a directory", "is not a regular file"),
        ("a fifo", "is not a regular file"),
        ("unreadable", "is not readable by this user"),
    ],
)
def test_a_token_file_that_is_no_plain_readable_file_refuses_before_gitlab_is_asked(
    glab: dict[str, Any], how: str, said: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    if how == "unreadable" and os.geteuid() == 0:
        pytest.skip("root reads every file")
    spoil(glab["token_file"], how, tmp_path)
    err = refused(NAMED, capsys)
    assert said in err and str(glab["token_file"]) in err
    assert HUB_READS == [()] and glab["forge"].calls == []
    if how == "unreadable":
        glab["token_file"].chmod(0o600)


# --- the command's shape ------------------------------------------------------------------------

END = ["--match-head-commit", SHA, "--subject", "s", "--body", "b"]


@pytest.mark.parametrize(
    "argv",
    [
        # the iid: a branch, a URL, a reference, zero, eleven digits
        ["glab", "mr", "merge", "agent-x/branch", *END],
        ["glab", "mr", "merge", f"https://{HOST}/{PATH}/-/merge_requests/1", *END],
        ["glab", "mr", "merge", "!2045", *END],
        ["glab", "mr", "merge", "0", *END],
        ["glab", "mr", "merge", "12345678901", *END],
        # a head that is no full lowercase sha
        ["glab", "mr", "merge", IID, "--match-head-commit", SHA[:8], "--subject", "s",
         "--body", "b"],
        ["glab", "mr", "merge", IID, "--match-head-commit", SHA.upper(), "--subject", "s",
         "--body", "b"],
        ["glab", "mr", "merge", IID, "--match-head-commit", "main", "--subject", "s",
         "--body", "b"],
        # a subject over two lines, or none
        ["glab", "mr", "merge", IID, "--match-head-commit", SHA, "--subject", "s\nmore",
         "--body", "b"],
        ["glab", "mr", "merge", IID, "--match-head-commit", SHA, "--subject", " ", "--body", "b"],
        ["glab", "mr", "merge", IID, "--match-head-commit", SHA, "--body", "b"],
        ["glab", "mr", "merge", IID, "--match-head-commit", SHA, "--subject", "s"],
        # another method, a merge later, a rebase, the source branch, another project, a token
        ["glab", "mr", "merge", IID, *END, "--rebase"],
        ["glab", "mr", "merge", IID, *END, "--merge"],
        ["glab", "mr", "merge", IID, *END, "--no-squash"],
        ["glab", "mr", "merge", IID, *END, "--auto-merge"],
        ["glab", "mr", "merge", IID, *END, "--when-pipeline-succeeds"],
        ["glab", "mr", "merge", IID, *END, "--remove-source-branch"],
        ["glab", "mr", "merge", IID, *END, "-R", "other/project"],
        ["glab", "mr", "merge", IID, *END, "--repo", "other/project"],
        ["glab", "mr", "merge", IID, *END, "--token", "x"],
        ["glab", "mr", "merge", IID, *END, "--sha", SHA],
        ["glab", "mr", "merge", IID, *END, "--match"],  # no abbreviation
        # other commands
        ["glab", "mr", "rebase", IID],
        ["glab", "mr", "create", "--title", "t", "--body", "b"],
        ["glab", "mr", "view", IID],
        ["glab", "mr", "approve", IID],
        ["glab", "api", "projects"],
        ["glab", "ci", "list"],
        ["glab"],
    ],
)  # fmt: skip
def test_the_command_takes_only_its_shape(
    glab: dict[str, Any], argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    refused(argv, capsys)
    assert glab["forge"].calls == [] and HUB_READS == []


def test_a_head_is_required_while_the_project_asks_for_no_approved_head(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    err = refused(MERGE, capsys)
    assert (
        f"not merged: !{IID}: the project asks for no approved head, so name the head to merge"
        " with --match-head-commit <sha>"
    ) in err
    assert glab["forge"].calls == []


def test_the_help_names_the_shape_and_the_sha(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["glab", "--help"])
    shown = " ".join(capsys.readouterr().out.split())
    assert "maity glab mr merge <iid> [--match-head-commit <sha>] --subject <text>" in shown
    assert "always sent to GitLab as the merge's sha" in shown


def test_no_code_path_names_a_rebase_or_a_merge_later() -> None:
    """The two modules that speak to GitLab hold the words only where they say what is never
    sent: as the constants the tests look for, and in prose."""
    names = (*gitlabapi.NEVER_SENT, gitlabapi.NEVER_CALLED)
    assert names == ("merge_when_pipeline_succeeds", "auto_merge", "/rebase")
    for module in (gitlabapi, glabmr):
        tree = ast.parse(Path(str(module.__file__)).read_text())
        prose: set[int] = set()  # the string constants that are docstrings or the two constants
        for node in ast.walk(tree):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                prose.add(id(node.value))
            named = [t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)]
            if module is gitlabapi and named in (["NEVER_SENT"], ["NEVER_CALLED"]):
                prose.update(id(inner) for inner in ast.walk(node))
        strings = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and id(node) not in prose
        ]  # fmt: skip
        assert len(strings) > 20  # the walk found the module's strings
        found = [text for text in strings if any(name in text for name in names)]
        assert found == [], (module.__name__, found)


def test_maity_gh_still_refuses_a_gitlab_project_and_names_this_command(
    glab: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(["gh", "pr", "merge", IID, *END], capsys)
    assert code == session_module.EXIT_REFUSED
    assert "maity gh works on GitHub only" in err and "maity glab mr merge" in err
