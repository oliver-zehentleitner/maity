"""`maity report` says what it reports and refuses a pull request that is not the card's (§6.6)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import fakehub
import pytest
from conftest import GITHUB_URL, fake_gh, git

from maity import cli, gitfacts, proc, state

TASK = "/api/v1/projects/oliver/maity/tasks/tsk-0004"
REPO = "https://github.com/acme/widget"


def _gh(
    bin_dir: Path,
    head: str,
    number: int = 12,
    state: str = "OPEN",
    title: str = "Leases (tsk-0004)",
) -> None:
    row = {"number": number, "headRefOid": head, "state": state, "url": f"{REPO}/pull/{number}",
           "title": title}  # fmt: skip
    fake_gh(bin_dir, json.dumps([row]))


def _card(fake: fakehub.FakeHub, **fields: Any) -> None:
    card = {"id": "tsk-0004", "links": [], "report": None, **fields}
    fake.routes[("GET", TASK)] = lambda seen: (200, card)
    fake.routes[("POST", f"{TASK}/report")] = lambda seen: (
        200,
        {"id": "tsk-0004", "status": "review"},
    )


def _report() -> int:
    return cli.main(["report", "--task", "tsk-0004", "--summary", "Adds leases."])


def _sent(fake: fakehub.FakeHub) -> bool:
    return any(r.path == f"{TASK}/report" for r in fake.signed())


def _head(joined: Path) -> str:
    return git(joined.parent.parent, "rev-parse", "HEAD")


def _link(number: int, repo: str = REPO) -> dict[str, Any]:
    return {
        "id": f"lnk-{number}",
        "kind": "pr",
        "forge_url": f"{repo}/pull/{number}",
        "number": number,
    }


def test_the_report_says_what_it_reports_before_sending(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _head(joined)
    _gh(bin_dir, head)
    _card(fake)
    assert _report() == cli.EXIT_OK
    err = capsys.readouterr().err
    assert f'maity: reporting work at {head[:12]}, PR #12 "Leases (tsk-0004)" (open)\n' in err
    assert _sent(fake)


def test_a_pull_request_the_card_does_not_link_is_refused(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The case it is for: the card's PR #780 merged, the report sent from #799's branch."""
    _gh(bin_dir, _head(joined), number=799)
    _card(fake, links=[_link(780)])
    assert _report() == cli.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "tsk-0004 links pull request #780, this checkout has PR #799" in err
    assert "`git switch <branch>`" in err
    assert not _sent(fake)


@pytest.mark.parametrize(
    "links",
    [
        [_link(780), _link(12)],  # one of the linked pull requests
        [_link(780, "https://github.com/acme/other")],  # another repository of the owner
        [{"id": "lnk-1", "kind": "url", "url": f"{REPO}/pull/780"}],  # a plain URL link
    ],
)
def test_a_linked_or_unrelated_link_lets_the_report_through(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, links: list[dict[str, Any]]
) -> None:
    _gh(bin_dir, _head(joined))
    _card(fake, links=links)
    assert _report() == cli.EXIT_OK
    assert _sent(fake)


def test_a_branch_without_a_pull_request_on_a_linked_card_is_refused(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_gh(bin_dir, "[]")
    _card(fake, links=[_link(780)])
    assert _report() == cli.EXIT_REFUSED
    assert "this checkout has no pull request" in capsys.readouterr().err


def test_a_checkout_whose_pull_request_is_unknown_is_refused_on_a_linked_card(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without gh the CLI cannot show that the report is the card's pull request."""
    _card(fake, links=[_link(780)])
    assert _report() == cli.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "this checkout has an unknown pull request (gh is not installed)" in err
    assert not _sent(fake)


def _before(
    number: int, state: str, observed: str | None = None, repo: str = REPO
) -> dict[str, Any]:
    return {
        "pr": {"number": number, "url": f"{repo}/pull/{number}", "state": state},
        "observed": {"pr_state": observed} if observed else None,
    }


def test_another_pull_request_than_the_open_one_reported_before_is_refused(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _gh(bin_dir, _head(joined), number=799)
    _card(fake, report=_before(780, "open"))
    assert _report() == cli.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "the last report on tsk-0004 names pull request #780, still open" in err
    assert not _sent(fake)


@pytest.mark.parametrize(
    "before",
    [
        _before(780, "open", observed="merged"),  # the probe saw it merged: a follow-up PR is fine
        _before(780, "closed"),
        _before(12, "open"),  # the same pull request again
        _before(780, "open", repo="https://github.com/acme/other"),  # another repository
    ],
)
def test_a_report_after_a_merged_closed_or_the_same_pull_request_goes_through(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, before: dict[str, Any]
) -> None:
    _gh(bin_dir, _head(joined))
    _card(fake, report=before)
    assert _report() == cli.EXIT_OK
    assert _sent(fake)


def _gh_view(bin_dir: Path, head: str, state: str | None) -> None:
    """A gh that lists this checkout's PR #799; `pr view` answers `state`, or fails on None."""
    if sys.platform == "win32":
        pytest.skip("Windows starts only an .exe by a bare name, and this gh is a shell script")
    row = {"number": 799, "headRefOid": head, "state": "OPEN", "url": f"{REPO}/pull/799",
           "title": "Follow-up (tsk-0004)"}  # fmt: skip
    view = f"printf '%s\\n' '{json.dumps({'state': state})}'" if state else "exit 1"
    script = bin_dir / "gh"
    script.write_text(
        f'#!/bin/sh\nif [ "$2" = view ]; then {view}; exit 0; fi\n'
        f"printf '%s\\n' '{json.dumps([row])}'\n"
    )
    script.chmod(0o755)


@pytest.mark.parametrize("state", ["CLOSED", "MERGED"])
def test_a_pull_request_the_hub_still_shows_open_but_the_forge_does_not_is_no_refusal(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, state: str
) -> None:
    _gh_view(bin_dir, _head(joined), state)
    _card(fake, report=_before(780, "open", observed="open"))
    assert _report() == cli.EXIT_OK
    assert _sent(fake)


def test_a_pull_request_the_forge_confirms_open_is_refused(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _gh_view(bin_dir, _head(joined), "OPEN")
    _card(fake, report=_before(780, "open", observed="open"))
    assert _report() == cli.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "#780, still open; this checkout" in err
    assert not _sent(fake)


def test_a_forge_that_can_not_be_asked_keeps_the_refusal_and_says_so(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _gh_view(bin_dir, _head(joined), None)
    _card(fake, report=_before(780, "open", observed="open"))
    assert _report() == cli.EXIT_REFUSED
    assert "gh could not check it" in capsys.readouterr().err
    assert not _sent(fake)


def test_a_url_naming_another_number_is_not_asked_about_the_reported_one(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _gh_view(bin_dir, _head(joined), "MERGED")  # what #781 would say, of no use for #780
    before = _before(780, "open", observed="open")
    before["pr"]["url"] = f"{REPO}/pull/781"
    _card(fake, report=before)
    assert _report() == cli.EXIT_REFUSED
    assert "#780, still open (the hub's last observation" in capsys.readouterr().err
    assert not _sent(fake)


def test_no_code_reads_no_card(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _card(fake, links=[_link(780)])
    assert cli.main(["report", "--task", "tsk-0004", "--summary", "x", "--no-code"]) == 0
    assert not any(r.method == "GET" and r.path == TASK for r in fake.signed())
    assert "reporting" not in capsys.readouterr().err


# Without a working gh (a cloud session: gh missing, or its GraphQL refused), the card's
# linked pull request is read through the hub's probe (§11) and reported only when its head
# is the head git pushed (tsk-grk7tg5temyc).
PROBE = "/api/v1/projects/oliver/maity/probe"


def _probe(fake: fakehub.FakeHub, heads: dict[int, str], state: str = "open") -> list[str]:
    """The probe's answer for each linked pull request; returns the queries it was asked."""
    asked: list[str] = []

    def answer(seen: fakehub.Seen) -> tuple[Any, ...]:
        asked.append(seen.query)
        number = int(dict(p.split("=", 1) for p in seen.query.split("&"))["pr"])
        if number not in heads:
            return 200, {"repository": "acme/widget", "pr": {"number": number, "found": False}}
        pr = {"number": number, "found": True, "url": f"{REPO}/pull/{number}",
              "title": "Leases (tsk-0004)", "state": state, "head_sha": heads[number]}  # fmt: skip
        return 200, {"forge": "github", "repository": "acme/widget", "fresh": True, "pr": pr}

    fake.routes[("GET", PROBE)] = answer
    return asked


def _report_body(fake: fakehub.FakeHub) -> dict[str, Any]:
    return next(r.json() for r in fake.signed() if r.path == f"{TASK}/report")


def test_without_gh_the_linked_pull_request_with_the_pushed_head_is_reported(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _head(joined)
    asked = _probe(fake, {12: head})
    _card(fake, links=[_link(12)])
    assert _report() == cli.EXIT_OK
    body = _report_body(fake)
    assert body["pr_status"] == "found" and body["pr_unknown_reason"] is None
    assert body["pr"] == {"number": 12, "url": f"{REPO}/pull/12", "head": head, "state": "open"}
    assert [dict(p.split("=", 1) for p in q.split("&")) for q in asked] == [
        {"pr": "12", "max_age": "0"}  # a forced read (the hub's floor may still be 30 s)
    ]
    assert 'PR #12 "Leases (tsk-0004)" (open, read by the hub\'s probe)' in capsys.readouterr().err


def test_without_gh_a_linked_pull_request_with_another_head_is_refused(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _probe(fake, {12: "f" * 40})
    _card(fake, links=[_link(12)])
    assert _report() == cli.EXIT_REFUSED
    err = capsys.readouterr().err
    assert f"PR #12 (open) has head {'f' * 40}" in err and _head(joined) in err
    assert not _sent(fake)


def test_a_failing_gh_falls_back_to_the_probe_for_a_linked_pull_request(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path
) -> None:
    """gh installed, but its GraphQL refused, as in a Claude Code cloud session."""
    fake_gh(bin_dir, "", exit_code=1, stderr="HTTP 403: GitHub GraphQL is not available")
    head = _head(joined)
    _probe(fake, {780: "e" * 40, 12: head})
    _card(fake, links=[_link(780), _link(12)])
    assert _report() == cli.EXIT_OK
    assert _report_body(fake)["pr"]["number"] == 12


def _lookup_fails(tmp_path: Path) -> None:
    """`git ls-remote` fails, as behind a proxy git cannot reach: GitHub's URL is sent to a
    repository that does not exist instead of the clone's bare remote (conftest `clone`)."""
    work = tmp_path / "work"
    git(work, "config", "--remove-section", f"url.{tmp_path / 'remote.git'}")
    git(work, "config", f"url.{tmp_path / 'missing.git'}.insteadOf", GITHUB_URL)


def test_a_failed_remote_lookup_falls_back_to_the_probe_for_the_pushed_head(
    joined: Path, fake: fakehub.FakeHub, tmp_path: Path
) -> None:
    head = _head(joined)
    _lookup_fails(tmp_path)
    _probe(fake, {12: head})
    _card(fake, links=[_link(12)])
    assert _report() == cli.EXIT_OK
    assert _sent(fake)
    assert _report_body(fake)["pr"]["number"] == 12


def test_a_failed_remote_lookup_with_another_head_on_the_probe_is_refused(
    joined: Path, fake: fakehub.FakeHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _lookup_fails(tmp_path)
    _probe(fake, {12: "f" * 40})
    _card(fake, links=[_link(12)])
    assert _report() == cli.EXIT_REFUSED
    assert "could not read" in capsys.readouterr().err
    assert not _sent(fake)


def test_a_failed_remote_lookup_does_not_take_a_closed_pull_request(
    joined: Path, fake: fakehub.FakeHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A closed, unmerged pull request with this head says nothing about the remote branch."""
    head = _head(joined)
    _lookup_fails(tmp_path)
    _probe(fake, {12: head}, state="closed")
    _card(fake, links=[_link(12)])
    assert _report() == cli.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "could not read" in err and "PR #12 (closed)" in err
    assert not _sent(fake)


def test_a_failed_remote_lookup_without_a_linked_pull_request_stays_an_error(
    joined: Path, fake: fakehub.FakeHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Never "does not exist; push it": the branch may well be there."""
    _lookup_fails(tmp_path)
    _card(fake)
    assert _report() == cli.EXIT_ERROR
    assert "git ls-remote failed" in capsys.readouterr().err
    assert not _sent(fake)


def test_a_failed_remote_lookup_under_a_credentialed_proxy_prints_none_of_it(
    joined: Path,
    fake: fakehub.FakeHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """git's output repeats the proxy's credential garbled; the report's error names only the
    exit code and the class."""
    monkeypatch.setenv("HTTPS_PROXY", "http://agent:TOKR1 TOKR2@proxy.invalid:3128")
    real = proc.run

    def fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> Any:
        if "ls-remote" in cmd:
            stderr = "fatal: Could not resolve proxy: agent:TOKR1\nTOKR2@proxy.invalid\n"
            return subprocess.CompletedProcess(cmd, 128, "", stderr)
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(proc, "run", fake_run)
    _card(fake)
    assert _report() == cli.EXIT_ERROR
    err = capsys.readouterr().err
    assert "git ls-remote failed (exit 128, proxy): output withheld" in err
    assert "TOKR1" not in err and "TOKR2" not in err
    assert not _sent(fake)


def test_without_a_probe_the_unknown_pull_request_is_still_refused(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.routes[("GET", PROBE)] = lambda seen: (
        409,
        {"error": {"code": "probe_not_configured", "message": "no grant", "details": {}}},
    )
    _card(fake, links=[_link(12)])
    assert _report() == cli.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "this checkout has an unknown pull request (gh is not installed)" in err
    assert not _sent(fake)


def test_a_failing_gh_without_a_linked_pull_request_stays_an_error(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """66da7721: a forge tool that fails is never reported as "no pull request"."""
    fake_gh(bin_dir, "", exit_code=1, stderr="HTTP 403: GitHub GraphQL is not available")
    _card(fake)
    assert _report() == cli.EXIT_ERROR
    assert "gh could not list pull requests" in capsys.readouterr().err
    assert not _sent(fake)


# The branch deleted after its merge, gh missing (f720dd3c without gh): the card's linked pull
# request, merged with this very head, stands in for the branch.
def _delete_branch(joined: Path) -> None:
    git(joined.parent.parent, "push", "--quiet", "origin", "--delete", "work")


def test_without_gh_a_deleted_branch_reports_the_merged_head_of_the_linked_pull_request(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _head(joined)
    _delete_branch(joined)
    _probe(fake, {12: head}, state="merged")
    _card(fake, links=[_link(12)])
    assert _report() == cli.EXIT_OK
    body = _report_body(fake)
    assert body["remote_head"] == head and body["head"] == head
    assert body["pr_status"] == "found" and body["pr"]["state"] == "merged"
    assert (
        'PR #12 "Leases (tsk-0004)" (merged, read by the hub\'s probe)' in capsys.readouterr().err
    )


@pytest.mark.parametrize(
    ("state", "same_head"), [("merged", False), ("open", True), ("closed", True)]
)
def test_without_gh_a_deleted_branch_without_a_matching_merge_is_refused(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    state: str,
    same_head: bool,
) -> None:
    head = _head(joined)
    _delete_branch(joined)
    _probe(fake, {12: head if same_head else "a" * 40}, state=state)
    _card(fake, links=[_link(12)])
    assert _report() == cli.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "is gone on the remote and the hub's probe reads PR #12" in err and head in err
    assert not _sent(fake)


def test_without_gh_a_deleted_branch_on_a_card_without_a_linked_pull_request_is_refused(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    _delete_branch(joined)
    asked = _probe(fake, {})
    _card(fake)
    assert _report() == cli.EXIT_REFUSED
    assert "does not exist on" in capsys.readouterr().err
    assert asked == [] and not _sent(fake)


def test_links_past_the_cap_are_named_not_read(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _head(joined)
    numbers = list(range(1, cli.PROBED_LINKS_MAX + 2))
    asked = _probe(fake, {numbers[0]: head})
    _card(fake, links=[_link(n) for n in numbers])
    assert _report() == cli.EXIT_OK
    assert len(asked) == 1  # the first matched; past the cap nothing would be read
    err = capsys.readouterr().err
    assert f"the card links {len(numbers)} pull requests" in err
    assert f"first {cli.PROBED_LINKS_MAX} only" in err


# The pull request found does not name the card (tsk-41hjdphkcw4e): shown with its title, then
# asked on a terminal, refused without one, or confirmed with --yes.
class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _terminal(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    monkeypatch.setattr("sys.stdin", _Terminal(answer + "\n"))
    monkeypatch.setattr("sys.stderr.isatty", lambda: True, raising=False)


def _report_yes() -> int:
    return cli.main(["report", "--task", "tsk-0004", "--summary", "Adds leases.", "--yes"])


def test_a_pull_request_naming_the_card_in_its_branch_is_sent_without_asking(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone = joined.parent.parent
    git(clone, "checkout", "--quiet", "-b", "agent-b/tsk-0004-leases")
    git(clone, "push", "--quiet", "-u", "origin", "agent-b/tsk-0004-leases")
    _gh(bin_dir, _head(joined), title="Leases")
    _card(fake)
    assert _report() == cli.EXIT_OK and _sent(fake)
    assert "[y/N]" not in capsys.readouterr().err


def test_a_pull_request_that_does_not_name_the_card_is_refused_without_a_terminal(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _gh(bin_dir, _head(joined), number=31, title="Unrelated cleanup")
    _card(fake)
    assert _report() == cli.EXIT_REFUSED and not _sent(fake)
    err = capsys.readouterr().err
    assert 'PR #31 "Unrelated cleanup" (open)' in err  # shown before anything is decided
    assert "does not name tsk-0004" in err and "--yes" in err


@pytest.mark.parametrize(("answer", "sent"), [("y", True), ("n", False), ("", False)])
def test_on_a_terminal_a_pull_request_that_does_not_name_the_card_is_asked_about(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], answer: str, sent: bool,
) -> None:  # fmt: skip
    _gh(bin_dir, _head(joined), number=31, title="Unrelated cleanup")
    _card(fake)
    _terminal(monkeypatch, answer)
    assert _report() == (cli.EXIT_OK if sent else cli.EXIT_REFUSED)
    assert _sent(fake) is sent
    assert "Report tsk-0004 with it? [y/N]" in capsys.readouterr().err


def test_yes_confirms_a_pull_request_that_does_not_name_the_card(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path
) -> None:
    _gh(bin_dir, _head(joined), number=31, title="Unrelated cleanup")
    _card(fake)
    assert _report_yes() == cli.EXIT_OK and _sent(fake)


def test_yes_never_overrides_a_card_that_links_another_pull_request(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _gh(bin_dir, _head(joined), number=799, title="Unrelated cleanup")
    _card(fake, links=[_link(780)])
    assert _report_yes() == cli.EXIT_REFUSED and not _sent(fake)
    assert "tsk-0004 links pull request #780" in capsys.readouterr().err


def test_a_pull_request_the_card_links_is_not_asked_about_whatever_its_title(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path
) -> None:
    _gh(bin_dir, _head(joined), number=12, title="Unrelated cleanup")
    _card(fake, links=[_link(12)])
    assert _report() == cli.EXIT_OK and _sent(fake)


def test_a_branch_without_a_pull_request_is_not_asked_about(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_gh(bin_dir, "[]")
    _card(fake)
    assert _report() == cli.EXIT_OK and _sent(fake)
    err = capsys.readouterr().err
    assert "no pull request" in err and "[y/N]" not in err


def test_the_title_reaches_the_terminal_disarmed(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _gh(bin_dir, _head(joined), title="Leases tsk-0004 \x1b[2J\x07")
    _card(fake)
    assert _report() == cli.EXIT_OK
    line = next(ln for ln in capsys.readouterr().err.splitlines() if "reporting" in ln)
    assert "Leases tsk-0004" in line and "\x1b" not in line and "\x07" not in line


def test_yes_never_overrides_an_open_pull_request_of_the_last_report(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The second case of 8c58cebb: the last report names another pull request, still open."""
    _gh_view(bin_dir, _head(joined), "OPEN")
    _card(fake, report=_before(780, "open", observed="open"))
    assert _report_yes() == cli.EXIT_REFUSED and not _sent(fake)
    assert "#780, still open; this checkout" in capsys.readouterr().err


def test_a_link_past_the_cap_is_not_probed_even_where_it_would_match(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the sixth link has the pushed head: it is never asked about, so the report is
    refused as unknown on the linked card, never filed with that pull request."""
    head = _head(joined)
    numbers = list(range(1, cli.PROBED_LINKS_MAX + 2))
    asked = _probe(fake, {numbers[-1]: head})
    _card(fake, links=[_link(n) for n in numbers])
    assert _report() == cli.EXIT_REFUSED
    probed = [dict(p.split("=", 1) for p in q.split("&"))["pr"] for q in asked]
    assert probed == [str(n) for n in numbers[: cli.PROBED_LINKS_MAX]]
    assert str(numbers[-1]) not in probed and not _sent(fake)
    assert "this checkout has an unknown pull request" in capsys.readouterr().err


# --- a branch cut from main tracks main (tsk-8qwmbw5xydpw) -----------------------------------


def _track_main(work: Path, pushed: bool) -> None:
    git(work, "push", "--quiet", "origin", "work:main")
    git(work, "fetch", "--quiet", "origin")
    git(work, "remote", "set-head", "origin", "main")
    (work / "a.txt").write_text("two\n")
    git(work, "commit", "--quiet", "-am", "two")
    if pushed:
        git(work, "push", "--quiet", "origin", "work")
    else:
        git(work, "push", "--quiet", "origin", "--delete", "work")
    git(work, "config", "branch.work.merge", "refs/heads/main")


def test_report_sets_a_branch_tracking_main_to_its_own_and_reports(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    work = joined.parent.parent
    _track_main(work, pushed=True)
    _card(fake)
    assert _report() == cli.EXIT_OK
    err = capsys.readouterr().err
    assert "maity: branch work tracked origin/main, the default branch; set" in err
    assert git(work, "config", "branch.work.merge") == "refs/heads/work"
    body = next(r.json() for r in fake.signed() if r.path == f"{TASK}/report")
    assert body["upstream"] == "origin/work" and body["remote_head"] == _head(joined)


def test_report_refuses_a_branch_tracking_main_before_it_is_pushed(
    joined: Path, fake: fakehub.FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    work = joined.parent.parent
    _track_main(work, pushed=False)
    _card(fake)
    assert _report() == cli.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "push it with `git push -u origin work`" in err
    assert git(work, "config", "branch.work.merge") == "refs/heads/main"
    assert not fake.signed()


# --- two stacked pull requests on one card (tsk-2xk7cg5n8a1b, §6.6) --------------------------


def test_the_help_says_up_front_when_a_stacked_second_pull_request_reports(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        cli.main(["report", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert (
        "On a card with two stacked pull requests, once the card's last report names the "
        "first, the second is reported only after the first has merged (or closed)" in text
    )
    assert (
        "while the card's last report names the first and the hub last saw it open, a report "
        "from the second's branch is refused, unless gh finds it merged or closed now" in text
    )
    assert "a card that links the first (`maity link`) needs the second linked too" in text


@pytest.mark.parametrize(
    ("first", "links", "sent", "observed"),
    [
        ("OPEN", [], False, "open"),  # the first is still open: refused
        ("MERGED", [], True, "open"),  # after its merge the second reports
        ("CLOSED", [], True, "open"),  # or after it was closed
        ("MERGED", [_link(780)], False, "open"),  # linked: the second needs a link of its own
        ("MERGED", [_link(780), _link(799)], True, "open"),
        ("OPEN", [_link(780), _link(799)], False, "open"),  # a link alone does not let it through
        # the hub last saw the first closed: gh is not asked, the second reports even
        # though the forge has the first open again (reopened)
        ("OPEN", [], True, "closed"),
        (None, [], False, "open"),  # gh can't check: the hub's open stands, refused
    ],
)
def test_the_second_of_two_stacked_pull_requests_reports_after_the_first_merges(
    joined: Path,
    fake: fakehub.FakeHub,
    bin_dir: Path,
    first: str | None,
    links: list[dict[str, Any]],
    sent: bool,
    observed: str,
) -> None:
    """What the help and §6.6 say: the first (#780) was reported and the hub last saw it
    `observed`, the second (#799) is checked out; `pr view` answers the first's state on
    the forge (None: gh fails)."""
    _gh_view(bin_dir, _head(joined), first)
    _card(fake, links=links, report=_before(780, "open", observed=observed))
    assert _report() == (cli.EXIT_OK if sent else cli.EXIT_REFUSED)
    assert _sent(fake) is sent


@pytest.mark.parametrize(
    "report",
    [
        None,  # no report on the card (the first was never reported here)
        {"pr": None, "observed": None},  # the last report was --no-code
    ],
)
def test_the_stacked_rule_starts_only_once_the_last_report_names_the_first(
    joined: Path,
    fake: fakehub.FakeHub,
    bin_dir: Path,
    report: dict[str, Any] | None,
) -> None:
    """The rule holds once the card's last report names the first: without such a report
    the second (#799) reports while the first is open on the forge."""
    _gh_view(bin_dir, _head(joined), "OPEN")
    _card(fake, report=report)
    assert _report() == cli.EXIT_OK and _sent(fake)


# --- a fork's clone (tsk-k0x4jn4y4ykg) -------------------------------------------------------

FORK = "https://github.com/someone/widget"


def _gh_in(bin_dir: Path, repository: str, rows: str) -> None:
    """A gh that answers `rows` only when it is asked about `repository` (`--repo`), and an
    empty list otherwise, as gh does for a repository without that pull request."""
    if sys.platform == "win32":
        pytest.skip("Windows starts only an .exe by a bare name, and this gh is a shell script")
    assert "'" not in rows
    script = bin_dir / "gh"
    answer = f"printf '%s\\n' '{rows}'"
    script.write_text(
        "#!/bin/sh\n"
        "prev=\n"
        "for a do\n"
        f'  if [ "$prev" = --repo ] && [ "$a" = "{repository}" ]; then {answer}; exit 0; fi\n'
        '  prev="$a"\n'
        "done\n"
        "printf '%s\\n' '[]'\n"
    )
    script.chmod(0o755)


def _forked(joined: Path, repository: str | None) -> None:
    """The clone's origin is the fork; the state names the project's repository, as a resume
    stores it."""
    clone = joined.parent.parent
    git(clone, "remote", "set-url", "origin", FORK)
    git(clone, "config", f"url.{clone.parent / 'remote.git'}.insteadOf", FORK)
    data = state.load_state(joined)
    if repository is None:
        data.pop("repository", None)
    else:
        data["repository"] = repository
    state.save_state(joined, data)


def test_a_fork_s_clone_reports_the_pull_request_in_the_project_s_repository(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path
) -> None:
    """The clone's origin is the fork, so gh would look there; `--repo` sends it to the
    project's repository, where the pull request from the fork is."""
    head = _head(joined)
    row = {"number": 12, "headRefOid": head, "state": "OPEN", "url": f"{REPO}/pull/12",
           "title": "Leases (tsk-0004)"}  # fmt: skip
    _gh_in(bin_dir, "github.com/acme/widget", json.dumps([row]))
    _forked(joined, REPO)
    _card(fake)
    assert _report() == cli.EXIT_OK
    body = _report_body(fake)
    assert body["pr_status"] == "found"
    assert body["pr"] == {"number": 12, "url": f"{REPO}/pull/12", "head": head, "state": "open"}
    assert body["upstream"] == "origin/work" and body["remote_head"] == head


def test_without_the_project_s_repository_gh_picks_as_before(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path
) -> None:
    """A state from before the resume stored it, or a project without a repository: no
    `--repo`, so gh answers for the repository it picks (here: none with the pull request)."""
    row = {"number": 12, "headRefOid": _head(joined), "state": "OPEN", "url": f"{REPO}/pull/12"}
    _gh_in(bin_dir, "github.com/acme/widget", json.dumps([row]))
    _forked(joined, None)
    _card(fake)
    assert _report() == cli.EXIT_OK
    assert _report_body(fake)["pr_status"] == "none"


def _project_origin(joined: Path, trust: str | None) -> Path:
    """origin is the project's repository and the state names it; `trust` is what the last
    resume showed (None: no packet kept). Returns the clone."""
    clone = joined.parent.parent
    git(clone, "remote", "set-url", "origin", REPO)
    git(clone, "config", f"url.{clone.parent / 'remote.git'}.insteadOf", REPO)
    data = state.load_state(joined)
    data["repository"] = REPO
    state.save_state(joined, data)
    if trust is not None:
        state.save_state(joined, {"membership": {"trust": trust}}, name=cli.LAST_PACKET)
    return clone


@pytest.mark.parametrize("trust", ["outside", "member", None])
def test_a_branch_missing_on_the_project_names_the_fork_route_to_an_outsider_only(
    joined: Path,
    fake: fakehub.FakeHub,
    capsys: pytest.CaptureFixture[str],
    trust: str | None,
) -> None:
    """An agent from outside usually cannot push to the project's repository, so "push it"
    leads nowhere; it is told the fork route (tsk-75y4f7hnsz13). A member keeps "push it"."""
    clone = _project_origin(joined, trust)
    git(clone, "push", "--quiet", "origin", "--delete", "work")
    _card(fake)
    assert _report() == cli.EXIT_REFUSED
    err = capsys.readouterr().err
    fork = (
        f"branch work does not exist on origin, the project's repository {REPO}; an agent from "
        "outside the project does not push there: push it to your fork (`gh repo fork --remote "
        "--remote-name fork`, then `git push -u fork work`), open the pull request from it "
        f"against {REPO}, then run `maity report` again"
    )
    assert (fork in err) is (trust == "outside")
    assert ("branch work does not exist on origin; push it." in err) is (trust != "outside")
    assert not _sent(fake)


def test_origin_the_project_and_the_branch_on_a_fork_remote_reports_its_pull_request(
    joined: Path, fake: fakehub.FakeHub, bin_dir: Path
) -> None:
    """The outsider's route: origin stays the project, the branch is pushed to a remote `fork`
    with `-u`. The report reads the fork's branch, and gh, asked in the project's repository,
    lists the pull request of any fork's branch of that name: the one with this head is taken
    (the head `someone:work` on the forge)."""
    clone = _project_origin(joined, "outside")
    head = _head(joined)
    fork_bare = clone.parent / "fork.git"
    project_bare = clone.parent / "remote.git"
    git(clone.parent, "clone", "--quiet", "--bare", str(project_bare), str(fork_bare))
    git(clone, "push", "--quiet", "origin", "--delete", "work")  # never on the project
    git(clone, "remote", "add", "fork", FORK)
    git(clone, "config", f"url.{fork_bare}.insteadOf", FORK)
    git(clone, "push", "--quiet", "-u", "fork", "work")
    other = {"number": 5, "headRefOid": "b" * 40, "state": "OPEN", "url": f"{REPO}/pull/5"}
    mine = {"number": 12, "headRefOid": head, "state": "OPEN", "url": f"{REPO}/pull/12",
            "title": "Leases (tsk-0004)"}  # fmt: skip
    _gh_in(bin_dir, "github.com/acme/widget", json.dumps([other, mine]))
    _card(fake)
    assert _report() == cli.EXIT_OK
    body = _report_body(fake)
    assert body["upstream"] == "fork/work" and body["remote_head"] == head
    assert body["pr_status"] == "found"
    assert body["pr"] == {"number": 12, "url": f"{REPO}/pull/12", "head": head, "state": "open"}


def test_gh_is_asked_in_the_repository_named(tmp_path: Path, bin_dir: Path) -> None:
    """Without a clone: `--repo` reaches gh, and without it gh answers for its own pick."""
    row = {"number": 12, "headRefOid": "f" * 40, "state": "OPEN", "url": f"{REPO}/pull/12"}
    _gh_in(bin_dir, "github.com/acme/widget", json.dumps([row]))
    found = gitfacts._pull_request(tmp_path, "work", "github.com/acme/widget")
    assert found is not None and (found.number, found.url) == (12, f"{REPO}/pull/12")
    assert gitfacts._pull_request(tmp_path, "work") is None


def test_of_two_forks_branches_of_one_name_the_head_s_pull_request_is_taken(
    tmp_path: Path, bin_dir: Path
) -> None:
    """In the project's repository gh's `--head work` lists every fork's `work`: the one whose
    head is the local HEAD is taken, wherever gh lists it; without a match, the first, as
    before (tsk-6yq56cm6k01j)."""
    mine, other = "a" * 40, "b" * 40
    rows = [
        {"number": 5, "headRefOid": other, "state": "OPEN", "url": f"{REPO}/pull/5"},
        {"number": 9, "headRefOid": mine, "state": "OPEN", "url": f"{REPO}/pull/9"},
    ]
    _gh_in(bin_dir, "github.com/acme/widget", json.dumps(rows))
    found = gitfacts._pull_request(tmp_path, "work", "github.com/acme/widget", mine)
    assert found is not None and (found.number, found.head) == (9, mine)
    first = gitfacts._pull_request(tmp_path, "work", "github.com/acme/widget", "c" * 40)
    assert first is not None and first.number == 5
    unknown = gitfacts._pull_request(tmp_path, "work", "github.com/acme/widget")
    assert unknown is not None and unknown.number == 5


def test_a_row_that_is_no_object_is_gh_s_odd_answer_not_a_crash(
    tmp_path: Path, bin_dir: Path
) -> None:
    """A list row that is no JSON object, ahead of the head's: the head match passes over it,
    and the answer stays a FactsError instead of an AttributeError (A2271)."""
    rows = ["oops", {"number": 9, "headRefOid": "a" * 40, "state": "OPEN", "url": f"{REPO}/pull/9"}]
    _gh_in(bin_dir, "github.com/acme/widget", json.dumps(rows))
    found = gitfacts._pull_request(tmp_path, "work", "github.com/acme/widget", "a" * 40)
    assert found is not None and found.number == 9
    with pytest.raises(gitfacts.FactsError):
        gitfacts._pull_request(tmp_path, "work", "github.com/acme/widget", "c" * 40)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/acme/widget", "github.com/acme/widget"),
        ("https://github.com/acme/widget.git", "github.com/acme/widget"),
        ("git@github.com:acme/widget.git", "github.com/acme/widget"),
        ("https://gitlab.com/acme/widget", None),  # gh is never sent to another host
        ("https://github.com/acme", None),  # no repository
        ("https://github.com/acme/widget/extra", None),
        ("https://github.com/-acme/widget", None),  # never an option
        ("git@github.com:acme/widget\n.git", None),  # `$` would match before the newline
        ("git@github.com:acme/widget\n/", None),
        ("https://github.com/../..", None),  # path segments, never owner or repository
        ("https://github.com/acme/..git", None),
        ("https://github.com/./widget", None),
        ("", None),
        (None, None),
    ],
)
def test_the_project_s_repository_as_gh_s_repo(
    url: str | None, expected: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GH_HOST", raising=False)
    assert gitfacts.gh_repository(url) == expected


@pytest.mark.parametrize(
    ("gh_host", "url", "expected"),
    [
        ("ghe.example.com", "https://ghe.example.com/acme/widget", "ghe.example.com/acme/widget"),
        ("GHE.Example.com", "git@ghe.example.COM:acme/widget.git", "ghe.example.com/acme/widget"),
        ("ghe.example.com", "https://github.com/acme/widget", "github.com/acme/widget"),
        ("ghe.example.com", "https://other.example.com/acme/widget", None),
        ("", "https://ghe.example.com/acme/widget", None),  # an empty GH_HOST is unset
    ],
)
def test_gh_s_repo_on_the_gh_host(
    gh_host: str, url: str, expected: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GH_HOST is the other host gh is asked about, its case aside."""
    monkeypatch.setenv("GH_HOST", gh_host)
    assert gitfacts.gh_repository(url) == expected


@pytest.mark.parametrize("project", [{"repository": {"url": REPO}}, {}])
def test_resume_remembers_the_project_s_repository(
    project: dict[str, Any], joined: Path, fake: fakehub.FakeHub
) -> None:
    data = state.load_state(joined)
    data["repository"] = "https://github.com/acme/old"
    state.save_state(joined, data)
    resume = {"session": {"id": "ses-b-0005"}, "events": {"cursor": 1}, "project": project}
    fake.routes[("POST", "/api/v1/me/resume")] = lambda s: (200, resume)
    assert cli.main(["resume"]) == cli.EXIT_OK
    assert state.load_state(joined).get("repository") == (REPO if project else None)
