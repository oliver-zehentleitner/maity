"""A repository's forge token source on the runner (tsk-4tsssng2mzkt, slice 2): the grant's
`forge_token_file`, the `forge_token` record a start writes beside the lead record, the file
among what no sandbox reads, what `check` finds at the file, the lead's prompt sentence and the
start's log line.

The token of these tests is a made-up value in no forge's token shape. No test compares a text
with it directly: `leaked` answers a bool, so a failing assertion shows no token either.
"""

from __future__ import annotations

import dataclasses
import json
import os
import shlex
import subprocess
import sys
import tomllib
import types
from pathlib import Path
from typing import Any

import pytest
import test_supervisor as stubbed
from maity_runner import adapters, capabilities, commands, config, supervisor, tokenlook, workspace
from maity_runner.asuser import AsUser
from test_adapters import PLACEMENT, context

from maity import clonecheck, forgetoken, ghpr

HOST = "gitlab.example.org"
REPOSITORY = f"{HOST}/g/sub/name"
PLACED = {**PLACEMENT, "workspace": {"repository": f"https://{REPOSITORY}.git"}}
TOKEN = "made-up-runnersidevalueofthesetests-0002"  # in no forge's token shape
NEEDLE = "runnersidevalueofthesetests"
TOKEN_PATH = "/etc/maity/gitlab-name.token"
BASE = """\
[hub]
url = "https://hub.example"
state_dir = "{state}"

[limits]
projects = ["oliver/maity"]
repositories = ["{repository}"]

[harness.claude-code]
[forges]
"{host}" = "gitlab"
"""

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the runner runs on POSIX only")


def leaked(*texts: str) -> bool:
    """Whether the token is in any of `texts`. A bool, so a failing assertion shows no text."""
    return any(NEEDLE in text for text in texts)


def parse(text: str) -> config.Config:
    return config.parse(tomllib.loads(text), Path("runner.toml"))


def problems(text: str) -> list[str]:
    with pytest.raises(config.ConfigError) as info:
        parse(text)
    return info.value.problems


def base(state: str = "/srv/state", repository: str = REPOSITORY) -> str:
    return BASE.format(state=state, repository=repository, host=HOST)


def toml_text(value: str) -> str:
    """`value` as a TOML basic string, every character outside printable ASCII escaped."""
    return json.dumps(value)


def granted(path: str = TOKEN_PATH, lead: bool = True, state: str = "/srv/state") -> str:
    grants = "pull_requests = true\nlead = true\n" if lead else ""
    return (
        base(state)
        + f'[repositories."{REPOSITORY}"]\n{grants}forge_token_file = {toml_text(path)}\n'
    )


LEAD = config.RepositoryGrant(pull_requests=True, lead=True, forge_token_file=TOKEN_PATH)


def placed(tmp_path: Path, harness_id: str = "claude-code", **overrides: Any) -> adapters.Context:
    """A placement of the GitLab repository whose grant names the token file."""
    data: dict[str, Any] = {"placement": PLACED, "forge": ghpr.GITLAB, "grant": LEAD}
    data.update(overrides)
    ctx = context(tmp_path, harness_id, **data)
    (ctx.clone / ".git").mkdir(parents=True, exist_ok=True)
    return ctx


# --- the configuration ------------------------------------------------------------------------


def test_a_configuration_without_a_token_file_has_none() -> None:
    cfg = parse(base() + f'[repositories."{REPOSITORY}"]\npull_requests = true\n')
    assert cfg.repositories[REPOSITORY].forge_token_file is None
    assert config.RepositoryGrant().forge_token_file is None


UMLAUT = "\N{LATIN SMALL LETTER O WITH DIAERESIS}"


@pytest.mark.parametrize(
    "path",
    [TOKEN_PATH, "/t", "/home/op/My Tokens/a b.tok", f"/home/j{UMLAUT}rg/gitlab.token", "/~/t"],
)
def test_a_token_file_is_taken_as_the_configuration_spells_it(path: str) -> None:
    """The path is the text the record carries: never expanded, resolved or normalised, since
    on an ssh host it names a file of that host. Every path taken is one the record's own
    reader takes."""
    cfg = parse(granted(path))
    assert cfg.repositories[REPOSITORY].forge_token_file == path
    text = forgetoken.record_text(forgetoken.Source(forgetoken.FILE, path))
    assert forgetoken.record_fields(text.encode()) == forgetoken.Source("file", path)


NOT_A_PATH = [
    "",
    "etc/token",
    "./token",
    "~/token",
    "/",
    "/etc/token/",
    "/etc//token",
    "/etc/./token",
    "/etc/../token",
    "/etc/to\tken",
    "/etc/to\nken",
    "/etc/to\x00ken",
    "/etc/to\x1bken",
    "/etc/to\N{RIGHT-TO-LEFT OVERRIDE}ken",
    "/etc/to\N{ZERO WIDTH SPACE}ken",
    "/" + "a" * forgetoken.PATH_MAX,
]


@pytest.mark.parametrize("path", NOT_A_PATH)
def test_a_path_the_record_cannot_name_is_refused_by_the_records_own_rule(path: str) -> None:
    found = problems(granted(path))
    assert len(found) == 1, found
    assert found[0].startswith(
        f"repositories.{REPOSITORY}.forge_token_file: expected an absolute path to the token file"
    )
    assert "`~` is not expanded" in found[0]
    # The same rule as the record's writer and reader: what is refused here is refused there.
    with pytest.raises(ValueError, match="not a source the forge_token record takes"):
        forgetoken.record_text(forgetoken.Source(forgetoken.FILE, path))


@pytest.mark.parametrize("value", ["true", "7", '["/etc/token"]'])
def test_a_token_file_that_is_no_string_is_refused(value: str) -> None:
    text = base() + f'[repositories."{REPOSITORY}"]\nforge_token_file = {value}\n'
    assert problems(text) == [f"repositories.{REPOSITORY}.forge_token_file: expected a string"]


@pytest.mark.parametrize(
    ("entry", "host"),
    [("github.com/o/n", "github.com"), ("git.example.org/g/p", "git.example.org")],
)
def test_a_token_file_is_for_a_gitlab_repository_only(entry: str, host: str) -> None:
    text = base(repository=entry) + f'[repositories."{entry}"]\nforge_token_file = "/t"\n'
    (found,) = problems(text)
    assert found.startswith(
        f"repositories.{entry}.forge_token_file: {host} is not a host [forges] lists as GitLab"
    )
    assert "`maity glab mr merge` reads it" in found


def test_gitlab_com_is_built_in_and_takes_a_token_file() -> None:
    entry = "gitlab.com/g/p"
    text = BASE.split("[forges]")[0].format(state="/srv/state", repository=entry)
    cfg = parse(text + f'[repositories."{entry}"]\nforge_token_file = "/t"\n')
    assert cfg.repositories[entry].forge_token_file == "/t"


def test_a_token_in_a_variable_is_refused_in_words_not_as_an_unknown_key() -> None:
    """The record's grammar knows an `env` source; neither side reads one yet. An admin who
    names it learns that, instead of `unknown key`."""
    grant = f'[repositories."{REPOSITORY}"]\nforge_token_env = "GITLAB_TOKEN"\n'
    assert problems(base() + grant) == [
        f"repositories.{REPOSITORY}.forge_token_env: a token in a variable is not built yet; "
        "name a token file with forge_token_file"
    ]
    both = problems(base() + grant + 'forge_token_file = "/t"\n')
    assert len(both) == 1 and "forge_token_env: a token in a variable" in both[0]
    other = problems(base() + f'[repositories."{REPOSITORY}"]\nforge_token = "/t"\n')
    assert other == [f"repositories.{REPOSITORY}.forge_token: unknown key"]


def test_check_explain_names_the_key_and_who_reads_the_file() -> None:
    said = commands.explain()
    assert "repositories.<name>.forge_token_file" in said
    assert "every process of the agents' user outside a sandbox can read it too" in said


# --- the record -------------------------------------------------------------------------------

RECORD = f"v1\nfile {TOKEN_PATH}\n"
# Every harness that gets the lead record, with and without a sandbox where it has one.
WRITTEN = [
    ("claude-code", True),
    ("claude-code", False),
    ("opencode", False),
    ("antigravity", False),
    ("stub", False),
]


@pytest.mark.parametrize(("harness_id", "sandbox"), WRITTEN)
def test_the_record_is_written_beside_the_lead_record_exactly_as_the_writer_gives_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness_id: str, sandbox: bool
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    folder = {"folder": tmp_path} if harness_id == "antigravity" else {}
    ctx = placed(tmp_path, harness_id, sandbox=sandbox, **folder)
    assert adapters.forge_token_record(ctx) == RECORD
    assert RECORD == forgetoken.record_text(forgetoken.Source(forgetoken.FILE, TOKEN_PATH))
    adapters.launch(ctx)
    records = ctx.agent_dir / "git"
    assert (records / ghpr.LEAD).read_text() == "lead\n"
    assert (records / forgetoken.RECORD).read_bytes() == RECORD.encode()
    assert (records / forgetoken.RECORD).stat().st_mode & 0o777 == 0o600
    assert not (ctx.clone / ".git" / "maity" / forgetoken.RECORD).exists()


def test_the_record_a_start_writes_is_read_back_by_maitys_own_reader_and_leads_to_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round trip through the real reader: a start's record, read as `maity glab mr merge`
    reads it (`forgetoken.source`, from the session's own environment), names the file the
    grant names, and `forgetoken.read` gets the token from it. The runner opens the file at no
    point: the start works the same with no file there."""
    root = tmp_path.resolve()
    token_file = root / "gitlab.token"
    grant = dataclasses.replace(LEAD, forge_token_file=str(token_file))
    monkeypatch.setenv("PATH", str(root))
    ctx = placed(root, grant=grant, sandbox=True)
    os.chmod(ctx.agent_dir.parent, 0o700)
    os.chmod(ctx.agent_dir.parent.parent, 0o700)
    launch = adapters.launch(ctx)  # no token file yet: the runner does not read it
    for name in ("MAITY_PLACEMENT", "GIT_COMMON_DIR", clonecheck.GIT_PRIVATE_ENV,
                 clonecheck.GIT_DEVICE_ENV, clonecheck.GIT_INODE_ENV):  # fmt: skip
        monkeypatch.setenv(name, launch.env[name])
    named = forgetoken.source(ctx.clone)
    assert named == forgetoken.Source("file", str(token_file))
    token_file.write_text(TOKEN + "\n")
    token_file.chmod(0o600)
    assert forgetoken.read(named).reveal() == TOKEN
    assert not leaked((ctx.agent_dir / "git" / forgetoken.RECORD).read_text())
    assert not leaked(" ".join(launch.argv), json.dumps(launch.env))


NOT_WRITTEN = [
    ("no token file", {"grant": config.RepositoryGrant(pull_requests=True, lead=True)}),
    ("no lead", {"grant": dataclasses.replace(LEAD, lead=False)}),
    ("no pull requests", {"grant": dataclasses.replace(LEAD, pull_requests=False)}),
    ("not gitlab", {"forge": ghpr.GITHUB}),
    ("no repository", {"placement": PLACEMENT}),
]


@pytest.mark.parametrize(("why", "overrides"), NOT_WRITTEN, ids=[row[0] for row in NOT_WRITTEN])
def test_without_the_lead_record_or_the_key_the_record_is_empty_and_a_former_one_is_cleared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, why: str, overrides: dict[str, Any]
) -> None:
    """A start that gets no token source empties the record a former start left, as the lead
    record beside it is emptied: maity reads an empty record as "no token source offered"."""
    monkeypatch.setenv("PATH", str(tmp_path))
    ctx = placed(tmp_path, sandbox=True)
    adapters.launch(ctx)
    record = ctx.agent_dir / "git" / forgetoken.RECORD
    assert record.read_text() == RECORD
    later = dataclasses.replace(ctx, **overrides)
    assert adapters.forge_token_record(later) == ""
    adapters.launch(later)
    assert record.read_bytes() == b""
    assert adapters.GITLAB_MERGE_PROMPT not in adapters._sandbox_prompt(later)


@pytest.mark.parametrize("sandbox", [True, False])
def test_a_codex_placement_gets_no_record_anywhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sandbox: bool
) -> None:
    """Codex's `maity` runs inside its sandbox and gets no lead record, so no token source
    either: nothing is written into its clone, where its records lie, and nothing beside."""
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(AsUser, "push_requests", lambda self, op, channel: {"skipped": None})
    ctx = placed(tmp_path, "codex", sandbox=sandbox, binary="/usr/bin/codex")
    assert adapters.lead_record(ctx) == "" and adapters.forge_token_record(ctx) == ""
    adapters.launch(ctx)
    assert not (ctx.clone / ".git" / "maity" / forgetoken.RECORD).exists()
    assert not (ctx.agent_dir / "git" / forgetoken.RECORD).exists()
    assert adapters.GITLAB_MERGE_PROMPT not in adapters._sandbox_prompt(ctx)


def test_a_path_the_record_cannot_name_never_reaches_a_record(tmp_path: Path) -> None:
    """The configuration refuses such a path; a grant built past it still writes nothing."""
    ctx = placed(tmp_path, grant=dataclasses.replace(LEAD, forge_token_file="/etc/../token"))
    with pytest.raises(ValueError, match="not a source the forge_token record takes"):
        adapters.forge_token_record(ctx)


# --- the sandbox ------------------------------------------------------------------------------


def hidden_for(cfg: config.Config, tmp_path: Path, as_user: AsUser, harness_id: str) -> Any:
    workspaces = tmp_path / "ws"
    clone = workspaces / "prj" / "agent-3"
    clone.mkdir(parents=True, exist_ok=True)
    under = tmp_path / "files"
    under.mkdir(exist_ok=True)
    target: Any = types.SimpleNamespace(as_user=as_user, agent_files=under, name="t",
                                        workspaces=workspaces, host="")  # fmt: skip
    place: Any = types.SimpleNamespace(repo=clone, path=clone)
    sup: Any = types.SimpleNamespace(cfg=cfg, log=lambda line: None)
    return supervisor.Supervisor._private(sup, target, place, None, harness_id)


def test_every_token_file_is_among_what_no_sandbox_reads(tmp_path: Path) -> None:
    """As the push key's file: every grant's token file, for every placement, so a sandboxed
    session of one project reads no other project's token either. Asserted here: both files
    are among the private paths the supervisor gives a placement of each of the four harnesses;
    Claude Code's sandbox settings name both in `denyRead` and `denyWrite`; Codex's
    configuration gives the other project's file `none`."""
    token_file = tmp_path.resolve() / "tokens" / "name.token"
    other = "/etc/maity/other.token"
    text = granted(str(token_file), state=str(tmp_path / "st"))
    text = text.replace(f'["{REPOSITORY}"]', f'["{REPOSITORY}", "gitlab.com/g/p"]')
    cfg = parse(text + f'[repositories."gitlab.com/g/p"]\nforge_token_file = "{other}"\n')
    for harness_id in ("claude-code", "codex", "antigravity", "opencode"):
        hidden = hidden_for(cfg, tmp_path, AsUser(), harness_id)
        assert token_file in hidden and Path(other) in hidden, harness_id
    hidden = hidden_for(cfg, tmp_path, AsUser(), "claude-code")
    fs = adapters.claude_settings(placed(tmp_path / "c", sandbox=True, private=hidden))
    for path in (str(token_file), other):
        assert path in fs["sandbox"]["filesystem"]["denyRead"]
        assert path in fs["sandbox"]["filesystem"]["denyWrite"]
    codex = adapters.codex_config(placed(tmp_path / "x", "codex", sandbox=True, private=hidden))
    assert f'"{other}" = "none"' in codex
    without = parse(base(str(tmp_path / "st")))
    assert token_file not in hidden_for(without, tmp_path, AsUser(), "claude-code")


def test_on_an_ssh_host_the_token_file_is_denied_as_the_configuration_spells_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is where the agents run. On an ssh host its path is that host's: never resolved
    on the runner's machine, and denied to the host's sandboxes as written."""
    monkeypatch.setattr(supervisor, "other_credentials", lambda *args: [])
    monkeypatch.setattr(supervisor, "other_scratches", lambda *args: [])
    link = tmp_path / "link.token"
    link.symlink_to(tmp_path / "elsewhere")  # here it is a link; on the host it is not looked at
    cfg = parse(granted(str(link), state=str(tmp_path / "st")))
    remote: Any = types.SimpleNamespace(here=False, direct=False, user=None)
    assert link in hidden_for(cfg, tmp_path, remote, "claude-code")


# --- the prompt -------------------------------------------------------------------------------


def test_the_merge_sentence_names_the_one_command_and_its_shape() -> None:
    assert adapters.GITLAB_MERGE_PROMPT == (
        " If you are this project's lead, merge a merge request with `maity glab mr merge <iid> "
        "--match-head-commit <sha> --subject <text> --body-file <file>`: a squash merge of exactly "
        "that head, and the only `maity glab` command."
    )


@pytest.mark.parametrize(("harness_id", "sandbox"), WRITTEN)
def test_a_lead_placement_with_a_token_source_is_told_of_the_merge_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness_id: str, sandbox: bool
) -> None:
    """One sentence after the GitLab part, wherever the record is written and nowhere else:
    the same placement without the token file gets the prompt it had."""
    monkeypatch.setenv("PATH", str(tmp_path))
    ctx = placed(tmp_path, harness_id, sandbox=sandbox)
    plain = dataclasses.replace(ctx, grant=dataclasses.replace(LEAD, forge_token_file=None))
    before = adapters._sandbox_prompt(plain)
    assert "maity glab" not in before and before.endswith(adapters.GITLAB_PROMPT)
    assert adapters._sandbox_prompt(ctx) == before + adapters.GITLAB_MERGE_PROMPT


def test_the_merge_sentence_follows_the_push_keys_prompt_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    ctx = placed(tmp_path, sandbox=True, push_key=True)
    prompt = adapters._sandbox_prompt(ctx)
    assert prompt.endswith(adapters.GITLAB_KEY_PROMPT + adapters.GITLAB_MERGE_PROMPT)
    assert prompt.count("maity glab mr merge") == 1


# --- the start's log line ----------------------------------------------------------------------

STATES = [
    ("claude-code", True, {}, "file, kept out of the session's sandbox"),
    ("claude-code", False, {}, "file, readable by every command of the session"),
    ("opencode", False, {}, "file, readable by every command of the session"),
    ("antigravity", False, {}, "file, readable by every command of the session"),
    ("stub", False, {}, "file, readable by every command of the session"),
    ("codex", True, {}, "none (not given to codex, which gets no lead record)"),
    ("claude-code", True, {"forge": ghpr.GITHUB}, "none (the repository is not GitLab's)"),
    (
        "claude-code", True, {"grant": dataclasses.replace(LEAD, lead=False)},
        "none (no lead record: the grant needs pull_requests = true and lead = true)",
    ),
]  # fmt: skip


@pytest.mark.parametrize(("harness_id", "sandbox", "overrides", "said"), STATES)
def test_the_start_names_the_source_kind_and_who_reads_it_never_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness_id: str, sandbox: bool,
    overrides: dict[str, Any], said: str,
) -> None:  # fmt: skip
    monkeypatch.setenv("PATH", str(tmp_path))
    ctx = placed(tmp_path, harness_id, sandbox=sandbox, **overrides)
    state = adapters.forge_token_state(ctx)
    assert state == said
    assert TOKEN_PATH not in state
    silent = dataclasses.replace(ctx, grant=config.RepositoryGrant(pull_requests=True, lead=True))
    assert adapters.forge_token_state(silent) is None


GITLAB_CONFIG = """\
[hub]
url = "https://hub.example"
state_dir = "{root}/st"

[limits]
projects = ["oliver/maity"]
repositories = ["gitlab.com/g/*"]

[backend.local]
workspaces = "{root}/ws"

[harness.stub]
modes = ["supervised", "interactive"]
exit_code = 1
run_seconds = 5

[repositories."gitlab.com/g/p"]
pull_requests = true
lead = true
forge_token_file = "{token}"
"""


def test_a_whole_start_writes_the_record_logs_the_kind_and_never_reads_the_token(
    tmp_path: Path,
) -> None:
    """A stub placement's start through the supervisor, with the token in its file: the record
    names the file, the log has one line with the source's kind, and the token is in no log
    line, no report, no argument and no environment of the session."""
    root = tmp_path.resolve()
    token_file = root / "gitlab.token"
    token_file.write_text(TOKEN + "\n")
    token_file.chmod(0o600)
    path = root / "runner.toml"
    path.write_text(GITLAB_CONFIG.format(root=root, token=token_file))
    (root / "st").mkdir(mode=0o700)
    cfg = config.load(path)
    assert cfg.local is not None
    repo = "https://gitlab.com/g/p"
    place = workspace.locate(cfg.local.workspaces, "maity", "agent-3")
    (place.path / ".git").mkdir(parents=True)
    (place.path / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {repo}.git\n')
    (place.path / ".git" / "maity").mkdir(mode=0o700)
    (place.path / ".git" / "maity" / "credential").write_text("mty1.crd-x.y")
    workspace.record(cfg.state_dir, place, "agt-3", "plc-0003")
    clock, reports, backend = stubbed.Clock(), stubbed.Reports(), stubbed.FakeTmux()
    logs: list[str] = []
    probes = {"stub": capabilities.Probe(None, None, None)}
    sup = supervisor.Supervisor(
        cfg, backend, reports, logs.append, probes, now=clock, rand=lambda: 0.5  # type: ignore[arg-type]
    )
    workspace_named = {"clone": "agent-3", "branch": None, "repository": repo}
    sup.update([stubbed.placement(workspace=workspace_named)])
    stubbed.settle(sup)
    ((_, argv, env),) = backend.started
    said = [line for line in logs if "forge token" in line]
    assert said == ["plc-0003: forge token: file, readable by every command of the session"]
    record = Path(env[clonecheck.GIT_PRIVATE_ENV]) / forgetoken.RECORD
    assert record.read_text() == f"v1\nfile {token_file}\n"
    assert not leaked(*logs, " ".join(argv), json.dumps(env), json.dumps(reports.sent))
    assert not any(str(token_file) in line for line in logs)


# --- check ------------------------------------------------------------------------------------


def checked(cfg: config.Config) -> list[tuple[str, str]]:
    report = commands.Report()
    commands._check_forge_tokens(report, cfg)
    assert not report.failed  # every finding is a warning, never an error
    assert not leaked(*(text for _, text in report.lines))
    return report.lines


def configured(token_file: Path, tmp_path: Path, lead: bool = True) -> config.Config:
    return parse(granted(str(token_file), lead=lead, state=str(tmp_path / "st")))


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    path = tmp_path.resolve() / "gitlab.token"
    path.write_text(TOKEN + "\n")
    path.chmod(0o600)
    return path


def first(lines: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The lines about the one repository's file, without the lines said once per runner."""
    return [(level, text) for level, text in lines if text.startswith("repositories.")]


WHERE = f"repositories.{REPOSITORY}: forge_token_file"


def test_check_says_nothing_without_a_token_file() -> None:
    assert checked(parse(base())) == []


def test_check_reads_the_file_as_the_merge_command_does_and_passes_one_token_line(
    token_file: Path, tmp_path: Path
) -> None:
    lines = checked(configured(token_file, tmp_path))
    assert first(lines) == [
        ("ok", f"{WHERE} {token_file} holds one token line the agents' user can read")
    ]


def test_check_warns_about_a_missing_file(token_file: Path, tmp_path: Path) -> None:
    token_file.unlink()
    assert first(checked(configured(token_file, tmp_path))) == [
        (
            "warn",
            f"{WHERE}: read as the agents' user, the token file {token_file} is not there; "
            "`maity glab mr merge` refuses until the file holds one line with the token",
        )
    ]


@pytest.mark.skipif(os.geteuid() == 0 if hasattr(os, "geteuid") else True, reason="root reads all")
def test_check_warns_about_a_file_the_agents_user_cannot_read(
    token_file: Path, tmp_path: Path
) -> None:
    token_file.chmod(0o000)
    ((level, text),) = first(checked(configured(token_file, tmp_path)))
    assert level == "warn"
    assert f"the token file {token_file} is not readable by this user" in text


def test_check_warns_about_a_link_in_the_files_place(token_file: Path, tmp_path: Path) -> None:
    link = token_file.with_name("link.token")
    link.symlink_to(token_file)
    ((level, text),) = first(checked(configured(link, tmp_path)))
    assert level == "warn"
    assert f"the token file {link} cannot be opened (a link in its place, or no file)" in text


def test_check_warns_about_a_directory_in_the_files_place(tmp_path: Path) -> None:
    where = tmp_path.resolve() / "tokens"
    where.mkdir()
    ((level, text),) = first(checked(configured(where, tmp_path)))
    assert level == "warn" and f"the token file {where} is not a regular file" in text


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"\n",
        TOKEN.encode() + b"\n" + TOKEN.encode() + b"\n",
        b"\n" + TOKEN.encode() + b"\n",
        TOKEN.encode() + b" trailing\n",
        TOKEN.encode() + b"\n\n",
        TOKEN.encode() + b"\x00\n",
        TOKEN.encode() + "\N{ZERO WIDTH SPACE}\n".encode(),
    ],
)
def test_check_warns_about_a_file_that_is_not_one_token_line_without_showing_it(
    token_file: Path, tmp_path: Path, content: bytes
) -> None:
    token_file.write_bytes(content)
    ((level, text),) = first(checked(configured(token_file, tmp_path)))
    assert level == "warn"
    assert f"the token file {token_file} does not hold exactly one line with a token" in text
    assert not leaked(text)


def test_check_warns_about_a_file_that_is_too_large(token_file: Path, tmp_path: Path) -> None:
    token_file.write_bytes(TOKEN.encode() * 200)
    ((level, text),) = first(checked(configured(token_file, tmp_path)))
    assert level == "warn"
    assert f"the token file {token_file} is larger than {forgetoken.TOKEN_FILE_MAX} bytes" in text
    assert not leaked(text)


REACHED = [
    (0o640, "group can read (mode 0640)"),
    (0o620, "group can write (mode 0620)"),
    (0o604, "others can read (mode 0604)"),
    (0o660, "group can read and write (mode 0660)"),
    (0o606, "others can read and write (mode 0606)"),
    (0o644, "group can read, others can read (mode 0644)"),
    (0o666, "group can read and write, others can read and write (mode 0666)"),
    (0o642, "group can read, others can write (mode 0642)"),
    (0o750, "group can read (mode 0750)"),  # the execute bit beside it is not named
]


@pytest.mark.parametrize(("mode", "reach"), REACHED)
def test_check_warns_with_who_can_do_what_about_a_file_group_or_others_can_read_or_write(
    token_file: Path, tmp_path: Path, mode: int, reach: str
) -> None:
    """One warning with who can read or write and the mode, not a refusal: who may read the
    file is the admin's choice. The merge command reads such a file; `check` only says who else
    can. The file is this user's own here, so the remedy is the owner's."""
    token_file.chmod(mode)
    assert first(checked(configured(token_file, tmp_path))) == [
        (
            "warn",
            f"{WHERE} {token_file}: {reach}; the agents' user owns the file, so "
            f"`chmod 600 {token_file}` keeps it to that user",
        )
    ]
    assert forgetoken.read(forgetoken.Source("file", str(token_file))).reveal() == TOKEN


@pytest.mark.parametrize("mode", [0o600, 0o400, 0o610, 0o601, 0o611, 0o700, 0o711])
def test_check_does_not_warn_about_execute_bits_alone(
    token_file: Path, tmp_path: Path, mode: int
) -> None:
    """An execute bit of group or others says nothing about who reads or replaces the token."""
    token_file.chmod(mode)
    assert first(checked(configured(token_file, tmp_path))) == [
        ("ok", f"{WHERE} {token_file} holds one token line the agents' user can read")
    ]


def owned_by(own: bool | None) -> Any:
    """The look, with the file's owner as another user's (False) or not said (None): a test
    cannot give a file away."""
    return lambda as_user, path: {**tokenlook.look(path), "own": own}


@pytest.mark.parametrize(
    ("mode", "reach"),
    [
        (0o604, "others can read (mode 0604)"),
        (0o660, "group can read and write (mode 0660)"),
        (0o644, "group can read, others can read (mode 0644)"),
        (0o620, "group can write (mode 0620)"),
    ],
)
def test_check_keeps_the_groups_read_in_the_remedy_for_a_file_of_another_users(
    token_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: int, reach: str
) -> None:
    """No `chmod 600` for a file the agents' user does not own, and the group that must hold
    that user is named before the command that gives the read to the group alone."""
    token_file.chmod(mode)
    monkeypatch.setattr(commands, "_token_look", owned_by(False))
    ((level, text),) = first(checked(configured(token_file, tmp_path)))
    assert (level, text) == (
        "warn",
        f"{WHERE} {token_file}: {reach}; another user owns the file: first make the file's "
        "group one whose only member is the agents' user (without that group the next command "
        f"takes the read of the agents' user away), then `chmod 640 {token_file}` gives the "
        "read to that group alone",
    )
    assert "chmod 600" not in text


def test_the_remedy_does_not_speak_of_leaving_a_read_the_group_does_not_have(
    token_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At 0604 the group cannot read, so `chmod 640` gives it the read: the sentence is the
    same for every mode it is printed for and says nothing of a read that is left."""
    token_file.chmod(0o604)
    monkeypatch.setattr(commands, "_token_look", owned_by(False))
    ((level, text),) = first(checked(configured(token_file, tmp_path)))
    assert level == "warn" and "others can read (mode 0604); another user owns the file" in text
    assert "leaves" not in text
    assert text.endswith(f"`chmod 640 {token_file}` gives the read to that group alone")


@pytest.mark.parametrize(("mode", "shown"), [(0o640, "0640"), (0o440, "0440"), (0o650, "0650")])
def test_check_still_names_the_group_for_a_file_of_another_users_only_its_group_reads(
    token_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: int, shown: str
) -> None:
    """The intended setup for such a file, and still a warning: it names who else reads the
    token, and no command, since there is none to run."""
    token_file.chmod(mode)
    monkeypatch.setattr(commands, "_token_look", owned_by(False))
    ((level, text),) = first(checked(configured(token_file, tmp_path)))
    assert (level, text) == (
        "warn",
        f"{WHERE} {token_file}: group can read (mode {shown}); another user owns the file, so "
        "every member of its group reads the token: keep that group to the agents' user alone",
    )
    assert "chmod" not in text


def test_check_gives_both_remedies_with_their_conditions_when_the_owner_is_not_known(
    token_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token_file.chmod(0o640)
    monkeypatch.setattr(commands, "_token_look", owned_by(None))
    assert first(checked(configured(token_file, tmp_path))) == [
        (
            "warn",
            f"{WHERE} {token_file}: group can read (mode 0640); if the agents' user owns the "
            f"file, `chmod 600 {token_file}` keeps it to that user; if another user owns it, "
            "first make the file's group one whose only member is the agents' user (without "
            "that group the next command takes the read of the agents' user away), then "
            f"`chmod 640 {token_file}` gives the read to that group alone",
        )
    ]


@pytest.mark.parametrize("own", [False, None])
def test_the_remedy_for_a_file_of_another_users_names_its_group_before_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, own: bool | None
) -> None:
    """`check` knows the owner, not who is in the file's group: the group to give the file
    and what the command does without it stand before `chmod 640`, which still reads back as
    one command for a path with a space."""
    spaced = tmp_path.resolve() / "my tokens" / "gitlab.token"
    spaced.parent.mkdir()
    spaced.write_text(TOKEN + "\n")
    spaced.chmod(0o644)
    monkeypatch.setattr(commands, "_token_look", owned_by(own))
    ((level, text),) = first(checked(configured(spaced, tmp_path)))
    assert level == "warn"
    group = text.index("first make the file's group one whose only member is the agents' user")
    loss = text.index("without that group the next command takes the read of the agents' user away")
    command = text.index("`chmod 640 ")
    assert text.index("another user owns") < group < loss < command
    assert text.count("chmod 640") == 1
    shown = text[command + 1 :].split("`", 1)[0]
    assert shlex.split(shown) == ["chmod", "640", str(spaced)]


@pytest.mark.parametrize("own", [True, False, None])
def test_the_remedys_command_quotes_a_path_with_a_space_for_a_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, own: bool | None
) -> None:
    """The line can be copied as it stands: the path is one shell word in every command."""
    spaced = tmp_path.resolve() / "my tokens" / "gitlab.token"
    spaced.parent.mkdir()
    spaced.write_text(TOKEN + "\n")
    spaced.chmod(0o644)
    monkeypatch.setattr(commands, "_token_look", owned_by(own))
    ((level, text),) = first(checked(configured(spaced, tmp_path)))
    assert level == "warn" and f"{WHERE} {spaced}: group can read, others can read" in text
    commands_shown = [part for part in text.split("`") if part.startswith("chmod ")]
    assert len(commands_shown) == (2 if own is None else 1)
    for shown in commands_shown:
        assert shlex.split(shown) == ["chmod", "600" if "600" in shown else "640", str(spaced)]


def test_a_file_of_another_users_that_nobody_else_reaches_is_no_finding(
    token_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(commands, "_token_look", owned_by(False))
    assert [level for level, _ in first(checked(configured(token_file, tmp_path)))] == ["ok"]


def test_check_says_both_findings_of_a_loose_file_that_is_no_token_line(
    token_file: Path, tmp_path: Path
) -> None:
    token_file.write_bytes(b"two\nlines\n")
    token_file.chmod(0o644)
    levels = [level for level, _ in first(checked(configured(token_file, tmp_path)))]
    assert levels == ["warn", "warn"]


def test_check_warns_that_the_key_gives_nothing_without_the_lead_grant(
    token_file: Path, tmp_path: Path
) -> None:
    lines = first(checked(configured(token_file, tmp_path, lead=False)))
    assert lines[0] == (
        "warn",
        f"{WHERE} gives nothing without pull_requests = true and lead = true: the token source "
        "is recorded only beside the lead record",
    )
    assert lines[1][0] == "ok"  # the file itself is still looked at


def test_check_warns_about_a_repository_entry_with_a_port(token_file: Path) -> None:
    entry = f"{HOST}:8443/g/sub/name"
    text = base(repository=entry) + (
        f'[repositories."{entry}"]\npull_requests = true\nlead = true\n'
        f'forge_token_file = "{token_file}"\n'
    )
    lines = first(checked(parse(text)))
    assert lines[0][0] == "warn" and "the repository entry has a port" in lines[0][1]
    assert "`maity glab mr merge` refuses" in lines[0][1]


def test_check_says_once_who_can_read_a_token_file(token_file: Path, tmp_path: Path) -> None:
    text = granted(str(token_file), state=str(tmp_path / "st"))
    cfg = parse(text + "[harness.codex]\n[harness.opencode]\n[harness.antigravity]\n")
    lines = [line for line in checked(cfg) if line not in first(checked(cfg))]
    assert lines == [
        (
            "warn",
            "forge_token_file: maity reads a token file as the agents' user, so every process "
            "of that user outside a sandbox can read it too; the runner keeps the file out of "
            "a sandbox's reach and does no more",
        ),
        (
            "warn",
            "forge_token_file: in the `single` layout the agents run as the runner's own user, "
            "so a token file is one more of that user's files that every unsandboxed session "
            "on this runner reads",
        ),
        (
            "warn",
            "forge_token_file: a token file counts as readable by every command of a session "
            "on the harness antigravity: the runner names it among the paths that harness is "
            "denied, and whether that keeps a session's command from the file is not "
            "established",
        ),
        (
            "ok",
            "forge_token_file: kept from the commands of a Claude Code placement that starts "
            "with its sandbox, where only `maity glab mr merge`, outside the sandbox, reads "
            "it; a Claude Code placement that starts without its sandbox reads it with every "
            "command",
        ),
        (
            "warn",
            "forge_token_file: no token source for codex, which gets no lead record (its "
            "`maity` runs inside its sandbox)",
        ),
        (
            "warn",
            "forge_token_file: every command of a session on the harness opencode can read "
            "the token file: the runner keeps it out of no sandbox there",
        ),
    ]


def test_check_does_not_warn_about_the_single_layout_where_the_agents_have_their_own_user(
    token_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = configured(token_file, tmp_path)
    assert cfg.local is not None
    own = dataclasses.replace(cfg, local=dataclasses.replace(cfg.local, layout="agent_user"))
    monkeypatch.setattr(commands, "_token_look", lambda as_user, path: tokenlook.look(path))
    assert not any("`single` layout" in text for _, text in checked(own))
    assert any("`single` layout" in text for _, text in checked(cfg))


def test_check_does_not_look_at_a_file_on_an_ssh_host_and_says_so(
    token_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = configured(token_file, tmp_path)
    looked: list[str] = []
    monkeypatch.setattr(commands, "_token_look", lambda as_user, path: looked.append(path))
    host: Any = types.SimpleNamespace()  # an ssh backend: only that there is one counts
    remote = dataclasses.replace(cfg, local=None, ssh=host)
    lines = checked(remote)
    assert looked == [] and first(lines) == []
    assert lines[-1] == (
        "warn",
        "forge_token_file: a token file on an ssh host is not looked at by check; the path is "
        "taken as that host's own, and `maity glab mr merge` says there what it finds",
    )


def test_check_runs_the_token_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import argparse

    monkeypatch.setenv("HOME", str(tmp_path))
    called: list[str] = []
    monkeypatch.setattr(commands, "_check_forge_tokens", lambda r, c: called.append("tokens"))
    path = tmp_path / "runner.toml"
    path.write_text(base(str(tmp_path / "st")))
    commands.cmd_check(
        argparse.Namespace(config=str(path), explain=False, offline=True, target=None)
    )
    assert called == ["tokens"]


# --- the look as the agents' user --------------------------------------------------------------


def test_the_look_returns_fixed_words_and_the_mode_never_the_token(token_file: Path) -> None:
    assert tokenlook.look(str(token_file)) == {"problem": None, "mode": 0o600, "own": True}
    token_file.write_bytes(TOKEN.encode() + b"\nmore\n")
    found = tokenlook.look(str(token_file))
    assert found["mode"] == 0o600 and "does not hold exactly one line" in found["problem"]
    assert not leaked(json.dumps(found))
    assert tokenlook.look("relative/token") == {
        "problem": "not a path the forge_token record takes", "mode": None, "own": None,
    }  # fmt: skip
    gone = tokenlook.look(str(token_file.with_name("gone")))
    assert gone["mode"] is None and gone["own"] is None and "is not there" in gone["problem"]


def test_the_look_says_whether_the_looking_user_owns_the_file(
    token_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only yes or no, by the user ids: no id, no name and nothing the file holds."""
    assert tokenlook.look(str(token_file))["own"] is True
    monkeypatch.setattr(os, "geteuid", lambda: token_file.stat().st_uid + 1)
    assert tokenlook.look(str(token_file)) == {"problem": None, "mode": 0o600, "own": False}
    monkeypatch.delattr(os, "geteuid")
    assert tokenlook.look(str(token_file)) == {"problem": None, "mode": 0o600, "own": None}


def test_the_look_gives_no_mode_of_what_a_link_names(token_file: Path) -> None:
    token_file.chmod(0o644)
    link = token_file.with_name("link.token")
    link.symlink_to(token_file)
    found = tokenlook.look(str(link))
    assert found["mode"] is None and found["own"] is None
    assert "a link in its place" in found["problem"]


def test_the_looks_module_prints_one_json_line_without_the_token(token_file: Path) -> None:
    """As `check` starts it for an agents' user of their own: this interpreter, isolated."""
    argv = [sys.executable, "-I", "-m", "maity_runner.tokenlook", str(token_file)]
    done = subprocess.run(argv, capture_output=True, text=True, check=False)
    assert done.returncode == 0 and not done.stderr
    assert json.loads(done.stdout) == {"problem": None, "mode": 0o600, "own": True}
    assert not leaked(done.stdout, done.stderr)
    token_file.write_bytes(TOKEN.encode() * 3 + b"\n" + TOKEN.encode())
    done = subprocess.run(argv, capture_output=True, text=True, check=False)
    assert done.returncode == 0 and not leaked(done.stdout, done.stderr)
    assert "does not hold exactly one line" in json.loads(done.stdout)["problem"]
    usage = subprocess.run(argv[:-1], capture_output=True, text=True, check=False)
    assert usage.returncode == 2 and usage.stdout == ""


class Sudo(AsUser):
    """An agents' user of their own, whose calls run here as this user: what `sudo -n -u` would
    start, without sudo."""

    ran: list[list[str]] = []

    def argv(self, argv: Any, env: dict[str, str] | None = None) -> list[str]:
        Sudo.ran.append(list(argv))
        return list(argv)


def test_for_an_agents_user_of_their_own_the_look_runs_as_that_user(token_file: Path) -> None:
    Sudo.ran.clear()
    as_user = Sudo(user="agents")
    assert commands._token_look(as_user, str(token_file)) == {
        "problem": None, "mode": 0o600, "own": True,
    }  # fmt: skip
    assert Sudo.ran == [[sys.executable, "-I", "-m", "maity_runner.tokenlook", str(token_file)]]
    token_file.chmod(0o640)
    token_file.write_bytes(b"a b\n")
    found = commands._token_look(as_user, str(token_file))
    assert found is not None and found["mode"] == 0o640
    assert "does not hold exactly one line" in found["problem"]


@pytest.mark.parametrize(
    "answer",
    [
        subprocess.CompletedProcess([], 1, "", "sudo: a password is required"),
        subprocess.CompletedProcess([], 0, "", ""),
        subprocess.CompletedProcess([], 0, "no json", ""),
        subprocess.CompletedProcess([], 0, "[]", ""),
        subprocess.CompletedProcess([], 0, '{"problem": 7, "mode": null}', ""),
        subprocess.CompletedProcess([], 0, '{"problem": null, "mode": "0600"}', ""),
        subprocess.CompletedProcess([], 0, '{"problem": null, "mode": true}', ""),
        subprocess.CompletedProcess([], 0, '{"problem": null, "mode": 99999}', ""),
        subprocess.CompletedProcess([], 0, '{"problem": null, "mode": 384, "own": 1}', ""),
        subprocess.CompletedProcess([], 0, '{"problem": null, "mode": 384, "own": "yes"}', ""),
        subprocess.TimeoutExpired(["sudo"], 20),
        OSError("no sudo"),
    ],
)
def test_a_look_without_an_answer_is_said_as_such_never_as_a_finding(
    token_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    def run(self: AsUser, argv: Any, **kwargs: Any) -> Any:
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(AsUser, "run", run)
    assert commands._token_look(AsUser(user="agents"), str(token_file)) is None
    monkeypatch.setattr(commands, "_token_look", lambda as_user, path: None)
    assert first(checked(configured(token_file, tmp_path))) == [
        ("warn", f"{WHERE} {token_file} could not be looked at as the agents' user")
    ]


def test_a_finding_from_the_agents_side_is_cleaned_and_cut(
    token_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    long = "x" * 1000 + "\x1b[31m"
    answer = subprocess.CompletedProcess([], 0, json.dumps({"problem": long, "mode": None}), "")
    monkeypatch.setattr(AsUser, "run", lambda self, argv, **kwargs: answer)
    found = commands._token_look(AsUser(user="agents"), str(token_file))
    assert found is not None and len(found["problem"]) <= commands.TOKEN_PROBLEM_MAX
    shown = subprocess.CompletedProcess(
        [], 0, json.dumps({"problem": "a\x1b[31mb\nc", "mode": None}), ""
    )
    monkeypatch.setattr(AsUser, "run", lambda self, argv, **kwargs: shown)
    found = commands._token_look(AsUser(user="agents"), str(token_file))
    assert found is not None and "\x1b" not in found["problem"] and "\n" not in found["problem"]
