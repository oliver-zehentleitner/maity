"""Push through the runner, pinned to the project repository, for a sandboxed Claude Code
placement: `git push` denied with the way named in the start prompt, and gh's login directory
hidden where the repository answers without a login (adapters, supervisor)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from typing import Any

import pytest
from conftest import REAL_ANSWERS_ANONYMOUSLY
from maity_runner import adapters, config, supervisor
from test_adapters import PLACEMENT, context

from maity import ghpr

REPOSITORY = "github.com/acme/widget"
PUSHING = {**PLACEMENT, "workspace": {"repository": f"https://{REPOSITORY}.git"}}
PUSH_RULES = ("git push", "git push *")


def settings(tmp_path: Path, **overrides: Any) -> dict[str, Any]:
    return adapters.claude_settings(context(tmp_path, **overrides))


def test_git_push_is_denied_where_push_goes_through_maity(tmp_path: Path) -> None:
    """Sandboxed Claude Code with a push record: no `git push` allow, its denies plain and as
    `git -C <clone>`, over a grant's own allow of it; every other subcommand stays allowed."""
    grant = config.RepositoryGrant(allow=("git push --dry-run *",))
    ctx = context(tmp_path, sandbox=True, placement=PUSHING, grant=grant)
    found = adapters.claude_settings(ctx)["permissions"]
    ws = str(ctx.clone)
    for rule in PUSH_RULES:
        assert f"Bash({rule})" in found["deny"]
        assert f"Bash(git -C {ws} {rule[len('git '):]})" in found["deny"]
    assert not [rule for rule in found["allow"] if rule.startswith(("Bash(git push",
                                                                    f"Bash(git -C {ws} push"))
                and rule != "Bash(git push --dry-run *)"]  # fmt: skip
    for sub in ("fetch", "pull", "commit"):
        assert f"Bash(git {sub} *)" in found["allow"]
        assert f"Bash(git -C {ws} {sub} *)" in found["allow"]


@pytest.mark.parametrize(
    "overrides",
    [{"sandbox": True}, {"placement": PUSHING},
     {"sandbox": True, "placement": {**PLACEMENT, "workspace": {"repository": "/srv/o/n"}}}],
    ids=["no-repository", "no-sandbox", "no-plain-repository"],
)  # fmt: skip
def test_git_push_stays_allowed_without_a_push_record_or_sandbox(
    tmp_path: Path, overrides: dict[str, Any]
) -> None:
    found = settings(tmp_path, **overrides)["permissions"]
    assert "Bash(git push *)" in found["allow"]
    assert not {f"Bash({rule})" for rule in PUSH_RULES} & set(found["deny"])


def test_the_start_prompt_names_maity_git_push(tmp_path: Path) -> None:
    """Only where `git push` is denied; elsewhere, and for Codex, the prompt is as before."""
    assert adapters.GIT_PUSH_PROMPT != adapters.GIT_PROMPT
    assert "`maity git push origin <branch>`" in adapters.GIT_PUSH_PROMPT
    assert "`git push origin <branch>`" not in adapters.GIT_PUSH_PROMPT.replace("maity git", "")
    pushing = adapters._sandbox_prompt(context(tmp_path / "p", sandbox=True, placement=PUSHING))
    assert pushing.startswith(adapters.GIT_PUSH_PROMPT)
    plain = adapters._sandbox_prompt(context(tmp_path / "n", sandbox=True))
    assert plain.startswith(adapters.GIT_PROMPT)
    codex = context(tmp_path / "c", "codex", binary="/usr/bin/codex", sandbox=True,
                    placement=PUSHING)  # fmt: skip
    assert adapters._sandbox_prompt(codex) == adapters.GIT_PROMPT


def test_a_gitlab_push_record_leaves_git_push_as_it_was(tmp_path: Path) -> None:
    """A sandboxed placement whose push record is GitLab's (`maity git push` refuses it) keeps
    `git push` and the plain prompt; the same placement with a GitHub record gets the deny,
    plain and as `git -C <clone>`, and the `maity git push` prompt."""
    placed = {**PLACEMENT, "workspace": {"repository": "https://gitlab.example.org/g/sub/p"}}
    for forge, denied in ((ghpr.GITLAB, False), (ghpr.GITHUB, True)):
        ctx = context(tmp_path / forge, sandbox=True, placement=placed, forge=forge)
        assert adapters.push_record(ctx).startswith("gitlab\n") is not denied
        found = adapters.claude_settings(ctx)["permissions"]
        ws = str(ctx.clone)
        rules = {f"Bash({rule})" for rule in PUSH_RULES}
        rules |= {f"Bash(git -C {ws} {rule[len('git '):]})" for rule in PUSH_RULES}
        assert rules & set(found["deny"]) == (rules if denied else set())
        assert ("Bash(git push *)" in found["allow"]) is not denied
        assert (f"Bash(git -C {ws} push *)" in found["allow"]) is not denied
        prompt = adapters._sandbox_prompt(ctx)
        assert prompt.startswith(adapters.GIT_PUSH_PROMPT if denied else adapters.GIT_PROMPT)


def test_the_forge_login_is_hidden_only_when_asked(tmp_path: Path) -> None:
    """Denied whole, for reading and writing, with `forge_login`; absent without it."""
    home, clone = tmp_path / "home", tmp_path / "ws" / "p" / "agent-3"
    login = home / ".config" / "gh"
    assert supervisor.FORGE_LOGIN == (".config/gh",)
    hidden = supervisor.private_paths(None, home, clone, maity_outside=True, forge_login=True)
    assert login in hidden
    assert login not in supervisor.private_paths(None, home, clone, maity_outside=True)
    fs = settings(tmp_path, sandbox=True, private=hidden)["sandbox"]["filesystem"]
    assert str(login) in fs["denyRead"] and str(login) in fs["denyWrite"]


def decide(harness_id: str, sandbox: bool, repository: str, public: bool,
           monkeypatch: pytest.MonkeyPatch,
           forge: str = ghpr.GITHUB) -> tuple[bool, list[str], list[str]]:  # fmt: skip
    """`Supervisor._forge_login` on a stand-in: its answer, its log, and what was asked."""
    asked: list[str] = []
    logged: list[str] = []

    def answers(name: str) -> bool:
        asked.append(name)
        return public

    monkeypatch.setattr(adapters, "answers_anonymously", answers)
    harness = config.Harness(harness_id, ("interactive",), "interactive")
    p = {"id": "plc-0003", "workspace": {"repository": repository}}
    sup = types.SimpleNamespace(log=logged.append)
    hidden = supervisor.Supervisor._forge_login(
        sup, p, harness, sandbox, forge  # type: ignore[arg-type]
    )
    return hidden, logged, asked


@pytest.mark.parametrize(("public", "state"), [(True, "public, login directory hidden"),
                                               (False, "private, unchanged")])  # fmt: skip
def test_the_login_follows_the_anonymous_answer_and_the_state_is_logged(
    monkeypatch: pytest.MonkeyPatch, public: bool, state: str
) -> None:
    hidden, logged, asked = decide("claude-code", True, f"https://{REPOSITORY}", public,
                                   monkeypatch)  # fmt: skip
    assert hidden is public and asked == [REPOSITORY]
    assert logged == [f"plc-0003: forge login: {state}"]
    assert ".config" not in logged[0] and "gh" not in logged[0].split()


@pytest.mark.parametrize(
    ("harness_id", "sandbox", "repository"),
    [("codex", True, REPOSITORY), ("opencode", True, REPOSITORY),
     ("claude-code", False, REPOSITORY), ("claude-code", True, ""),
     ("claude-code", True, "github.com:2222/o/n")],
)  # fmt: skip
def test_other_placements_keep_the_login_unasked(
    monkeypatch: pytest.MonkeyPatch, harness_id: str, sandbox: bool, repository: str
) -> None:
    assert decide(harness_id, sandbox, repository, True, monkeypatch) == (False, [], [])


GITLAB_REPOSITORY = "gitlab.example.org/g/sub/p"


FORGES = (("gitlab.example.org", ghpr.GITLAB),)
# A GitLab repository with a push record, and two without one: a port, and a path the push
# record does not take (`gitpush.plain_repository`). `[forges]` names all three by their host.
GITLAB_PLACED = [
    (f"https://{GITLAB_REPOSITORY}", True),
    ("ssh://git@gitlab.example.org:2222/g/p.git", False),
    ("https://gitlab.example.org/g", False),
]


@pytest.mark.parametrize(("repository", "recorded"), GITLAB_PLACED,
                         ids=["push-record", "port", "no-recorded-path"])  # fmt: skip
@pytest.mark.parametrize("public", [True, False])
def test_a_gitlab_repository_has_the_login_hidden_and_is_never_asked(
    monkeypatch: pytest.MonkeyPatch, public: bool, repository: str, recorded: bool
) -> None:
    """tsk-6c02a52txsxn: every sandboxed Claude Code placement of a repository the runner's
    `[forges]` makes GitLab's starts with gh's login directory hidden, whatever the repository
    would answer and whether or not it has a push record (review round 1 of #2817: a
    repository with a port has none); the anonymous check is not run for it, and the log
    names the state in its own words."""
    forge = config.forge_of(FORGES, repository)
    assert forge == ghpr.GITLAB
    assert bool(adapters.pushed_repository("claude-code", {"workspace": {
        "repository": repository}})) is recorded  # fmt: skip
    hidden, logged, asked = decide("claude-code", True, repository, public, monkeypatch, forge)
    assert hidden is True and asked == []
    assert logged == ["plc-0003: forge login: gitlab, login directory hidden"]
    assert adapters.LOGIN_GITLAB not in (adapters.LOGIN_PUBLIC, adapters.LOGIN_PRIVATE)
    assert ".config" not in logged[0] and "gh" not in logged[0].split()


@pytest.mark.parametrize(
    ("harness_id", "sandbox"),
    [("codex", True), ("opencode", True), ("antigravity", True), ("claude-code", False)],
)  # fmt: skip
def test_other_gitlab_placements_keep_the_login_unasked(
    monkeypatch: pytest.MonkeyPatch, harness_id: str, sandbox: bool
) -> None:
    """As for GitHub: another harness, and Claude Code without its sandbox, keep gh's login
    directory readable on a GitLab repository, nothing asked and nothing logged."""
    for repository, _ in GITLAB_PLACED:
        assert decide(harness_id, sandbox, repository, True, monkeypatch, ghpr.GITLAB) == (
            False, [], [],
        )  # fmt: skip


@pytest.mark.parametrize("repository", ["", "/srv/g/p"])
def test_a_placement_without_a_repository_host_is_no_gitlab_placement(
    monkeypatch: pytest.MonkeyPatch, repository: str
) -> None:
    """No repository, or one that names no host: `[forges]` has nothing to list it by, so it
    is not GitLab's, and without a push record nothing is hidden, asked or logged."""
    forge = config.forge_of(FORGES, repository)
    assert forge == ghpr.GITHUB
    assert decide("claude-code", True, repository, True, monkeypatch, forge) == (False, [], [])


def test_a_gitlab_placement_with_the_login_hidden_keeps_its_git_push(tmp_path: Path) -> None:
    """What the hidden login changes in a sandboxed GitLab placement's settings: gh's directory
    in the sandbox's two deny lists, as for a public GitHub repository, and nothing about the
    push: `git push` stays allowed, and no push goes through `maity`."""
    home, clone = tmp_path / "home", tmp_path / "st" / "ws" / "p" / "agent-3"
    login = home / ".config" / "gh"
    placed = {**PLACEMENT, "workspace": {"repository": f"https://{GITLAB_REPOSITORY}"}}
    hidden = supervisor.private_paths(None, home, clone, maity_outside=True, forge_login=True)
    ctx = context(tmp_path, sandbox=True, placement=placed, forge=ghpr.GITLAB, private=hidden)
    assert adapters.pushes_through_maity(ctx) is False
    found = adapters.claude_settings(ctx)
    fs = found["sandbox"]["filesystem"]
    assert str(login) in fs["denyRead"] and str(login) in fs["denyWrite"]
    assert "Bash(git push *)" in found["permissions"]["allow"]
    assert not {f"Bash({rule})" for rule in PUSH_RULES} & set(found["permissions"]["deny"])


def test_no_login_is_hidden_without_a_push_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """The login follows the push record's own predicate (`adapters.pushed_repository`): a
    further harness whose `maity` runs outside its sandbox but that has no push record keeps
    its login, unasked."""
    monkeypatch.setattr(supervisor, "MAITY_OUTSIDE_HARNESSES", ("claude-code", "opencode"))
    assert decide("opencode", True, REPOSITORY, True, monkeypatch) == (False, [], [])
    assert decide("claude-code", True, REPOSITORY, True, monkeypatch)[0] is True


def fake_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> Path:
    """A git first on PATH (the system's after it, for `env`) that notes its arguments and
    environment, then runs `body`."""
    if sys.platform == "win32":
        pytest.skip("a shell-script git")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    noted = tmp_path / "noted"
    (bin_dir / "git").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {noted}.argv\n'
                                 f"env > {noted}.env\npwd > {noted}.cwd\n{body}\n")  # fmt: skip
    (bin_dir / "git").chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(bin_dir), "/usr/bin", "/bin"]))
    return noted


def test_the_anonymous_ls_remote_carries_no_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GH_TOKEN", "not-a-token")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    noted = fake_git(tmp_path, monkeypatch, "exit 0")
    assert REAL_ANSWERS_ANONYMOUSLY(REPOSITORY) is True
    argv = Path(f"{noted}.argv").read_text().splitlines()
    url = f"https://{REPOSITORY}.git"
    assert argv[argv.index("ls-remote") :] == ["ls-remote", "--", url, "HEAD"]
    assert "credential.helper=" in argv and "http.followRedirects=false" in argv
    env = dict(line.split("=", 1) for line in Path(f"{noted}.env").read_text().splitlines()
               if "=" in line)  # fmt: skip
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull and env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_ALLOW_PROTOCOL"] == "https"
    assert env["HTTPS_PROXY"] == "http://proxy.invalid:3128"
    assert "GH_TOKEN" not in env and "GIT_CONFIG_COUNT" not in env
    assert env["HOME"] != os.environ["HOME"]
    assert env["HOME"] == Path(f"{noted}.cwd").read_text().strip()
    assert os.path.dirname(env["HOME"]) in env["GIT_CEILING_DIRECTORIES"].split(os.pathsep)
    assert not Path(env["HOME"]).exists()  # an empty directory of its own, gone afterwards


def test_the_anonymous_ls_remote_narrows_to_the_operators_protocols(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An operator's GIT_ALLOW_PROTOCOL narrows the https the check asks for, never widens it."""
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "ssh:file")
    noted = fake_git(tmp_path, monkeypatch, "exit 0")
    REAL_ANSWERS_ANONYMOUSLY(REPOSITORY)
    assert "GIT_ALLOW_PROTOCOL=" in Path(f"{noted}.env").read_text().splitlines()


def test_the_anonymous_ls_remote_reads_no_repository_above_its_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repository around the temp directory: its configuration (a URL rewrite, a credential
    helper) does not reach the check's git. The real git, asked for its configuration in the
    check's own directory and environment, sees none of it; the same git without the ceiling
    does (the control)."""
    git = shutil.which("git")
    if git is None:
        pytest.skip("no git")
    outer = tmp_path / "outer"
    subprocess.run([git, "init", "--quiet", str(outer)], check=True)
    for key, value in [("url.https://elsewhere.invalid/.insteadOf", "https://github.com/"),
                       ("credential.helper", "!echo planted")]:  # fmt: skip
        subprocess.run([git, "-C", str(outer), "config", key, value], check=True)
    (outer / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(outer / "tmp"))
    real_run = subprocess.run
    seen: dict[str, str] = {}

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        def config(env: dict[str, str]) -> str:
            shown = real_run([git, "config", "--list", "--show-origin"], cwd=kwargs["cwd"],
                             env=env, capture_output=True, text=True, check=False)  # fmt: skip
            return shown.stdout

        seen["pinned"] = config(kwargs["env"])
        unpinned = {k: v for k, v in kwargs["env"].items() if k != "GIT_CEILING_DIRECTORIES"}
        seen["control"] = config(unpinned)
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", run)
    assert REAL_ANSWERS_ANONYMOUSLY(REPOSITORY) is True
    assert "elsewhere.invalid" in seen["control"] and "planted" in seen["control"]
    assert "elsewhere.invalid" not in seen["pinned"] and "planted" not in seen["pinned"]


@pytest.mark.parametrize("body", ["exit 128", "exit 1", "exec sleep 5"])
def test_no_anonymous_answer_reads_as_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    fake_git(tmp_path, monkeypatch, body)
    assert REAL_ANSWERS_ANONYMOUSLY(REPOSITORY, timeout=0.5) is False


class _NoTempDirectory:
    """A TemporaryDirectory that cannot be made."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise OSError(28, "No space left on device")


class _StuckTempDirectory(tempfile.TemporaryDirectory):  # type: ignore[type-arg]
    """A TemporaryDirectory that is made, then cannot be removed."""

    def __exit__(self, *exc: Any) -> None:
        super().__exit__(*exc)
        raise OSError(16, "Device or resource busy")


@pytest.mark.parametrize("temp", [_NoTempDirectory, _StuckTempDirectory],
                         ids=["not-made", "not-removed"])  # fmt: skip
def test_a_temp_directory_failure_reads_as_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, temp: type
) -> None:
    """The empty directory's creation and removal fall under the same rule as the git call: an
    OSError there answers private, never propagates, though git itself would answer."""
    fake_git(tmp_path, monkeypatch, "exit 0")
    monkeypatch.setattr(tempfile, "TemporaryDirectory", temp)
    assert REAL_ANSWERS_ANONYMOUSLY(REPOSITORY) is False


def test_no_git_reads_as_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert REAL_ANSWERS_ANONYMOUSLY(REPOSITORY) is False
