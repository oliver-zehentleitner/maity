"""The exact environment each of the runner's network calls passes, and the line a failed one
leaves (runner/skills.py, runner/venvs.py): the git fetch for the Keep the Why skill, the git
fetch for a clone's lock, and the venv and pip runs that install from it.

Each call starts from a parent environment that holds every variable either list keeps, plus
decoys (git, ssh and pip settings, other trust roots, a secret); the dict that reaches the
subprocess is compared whole, so a variable added or dropped for any call fails here.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from conftest import posix
from maity_runner import skills, venvs

# The runner and its fetches are POSIX, as test_skills.py is.
pytestmark = posix

H = "a" * 64
LOCK = f"anyio==4.15.1 --hash=sha256:{H}\n"
COMMIT = "c" * 40

# Every variable a list keeps today.
KEPT = {
    "HOME": "/home/operator",
    "LANG": "C.UTF-8",
    "https_proxy": "http://lower-https.example:3128",
    "HTTPS_PROXY": "http://upper-https.example:3128",
    "http_proxy": "http://lower-http.example:3128",
    "HTTP_PROXY": "http://upper-http.example:3128",
    "all_proxy": "socks5://lower-all.example:1080",
    "ALL_PROXY": "socks5://upper-all.example:1080",
    "no_proxy": "localhost",
    "NO_PROXY": "127.0.0.1",
    "SSL_CERT_FILE": "/etc/ssl/runner.pem",
    "SSL_CERT_DIR": "/etc/ssl/runner",
    "GIT_SSL_CAINFO": "/etc/ssl/git.pem",
    "GIT_SSL_CAPATH": "/etc/ssl/git",
}
# Nothing of these reaches any call (the ones a call sets itself it sets to its own value).
DECOYS = {
    "LC_ALL": "de_AT.UTF-8",
    "USER": "operator",
    "TMPDIR": "/var/operator/tmp",
    "GIT_DIR": "/elsewhere/.git",
    "GIT_CONFIG_PARAMETERS": "'core.sshCommand=evil'",
    "GIT_CONFIG_GLOBAL": "/home/operator/.gitconfig",
    "GIT_CONFIG_NOSYSTEM": "0",
    "GIT_ALLOW_PROTOCOL": "ext:file:https",
    "GIT_ASKPASS": "/usr/bin/askpass",
    "GIT_SSH_COMMAND": "ssh -o ProxyCommand=evil",
    "GIT_TERMINAL_PROMPT": "1",
    "SSH_AUTH_SOCK": "/run/ssh-agent.sock",
    "SSH_ASKPASS": "/usr/bin/ssh-askpass",
    "PIP_INDEX_URL": "https://evil.example/simple",
    "PIP_NO_BINARY": ":all:",
    "PIP_CONFIG_FILE": "/home/operator/pip.conf",
    "PIP_ONLY_BINARY": ":none:",
    "PIP_NO_INPUT": "0",
    "REQUESTS_CA_BUNDLE": "/etc/ssl/requests.pem",
    "CURL_CA_BUNDLE": "/etc/ssl/curl.pem",
    "PYTHONPATH": "/home/operator/lib",
    "PYTHONNOUSERSITE": "0",
    "GH_TOKEN": "ghp_notarealtoken",
    "MAITY_SECRET_TOKEN": "s3cr3t-value",
}
GIT_SET = {
    "GIT_TERMINAL_PROMPT": "0",
    "GCM_INTERACTIVE": "never",
    "GIT_ASKPASS": "",
    "SSH_ASKPASS": "",
    "GH_PROMPT_DISABLED": "1",
    "GIT_ALLOW_PROTOCOL": "https",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
}
PIP_SET = {
    "PIP_CONFIG_FILE": os.devnull,
    "PIP_ONLY_BINARY": ":all:",
    "PIP_NO_INPUT": "1",
    "PYTHONNOUSERSITE": "1",
}
GIT_NAMES = ("PATH", "HOME", "LANG", "https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY",
             "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
             "GIT_SSL_CAINFO", "GIT_SSL_CAPATH")  # fmt: skip
PIP_NAMES = ("PATH", "HOME", "LANG", "https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY",
             "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY", "SSL_CERT_FILE",
             "SSL_CERT_DIR")  # fmt: skip


@pytest.fixture
def parent(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The runner's environment for one call: the real PATH (git and python3 are found on it),
    every kept variable and every decoy, nothing else."""
    path = os.environ["PATH"]
    for name in list(os.environ):
        monkeypatch.delenv(name)
    given = {"PATH": path, **KEPT, **DECOYS}
    for name, value in given.items():
        monkeypatch.setenv(name, value)
    return given


def _git_env(given: dict[str, str], git_dir: Path) -> dict[str, str]:
    return {**{k: given[k] for k in GIT_NAMES}, **GIT_SET, "GIT_DIR": str(git_dir)}


def _pip_env(given: dict[str, str], names: tuple[str, ...]) -> dict[str, str]:
    return {**{k: given[k] for k in names}, **PIP_SET}


class Recorder:
    """subprocess.run as the calls use it: each call's argv and env, answered by `answer`."""

    def __init__(self, answer: Any = None) -> None:
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        self.answer = answer

    def __call__(
        self, argv: list[str], *, env: dict[str, str], **_: object
    ) -> subprocess.CompletedProcess[bytes]:
        self.calls.append((list(argv), dict(env)))
        if self.answer is not None:
            return self.answer(argv)  # type: ignore[no-any-return]
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    def git_verbs(self) -> list[str]:
        """The git subcommand of each call (after `git -c core.hooksPath=...`)."""
        return [argv[3] for argv, _ in self.calls]


def test_the_skill_fetch_passes_exactly_the_kept_list_and_its_own_git_settings(
    tmp_path: Path, parent: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def answer(argv: list[str]) -> subprocess.CompletedProcess[bytes]:
        out = f"{COMMIT}\n".encode() if "rev-parse" in argv else b""
        return subprocess.CompletedProcess(argv, 0, out, b"")

    run = Recorder(answer)
    monkeypatch.setattr(subprocess, "run", run)
    git_dir = tmp_path / "fetch"
    with pytest.raises(skills.Unavailable, match="has no skills/keep-the-why/"):
        skills._fetch(git_dir, "https://example.invalid/ktw", COMMIT, "skills/keep-the-why",
                      tmp_path / "into")  # fmt: skip
    assert run.git_verbs() == ["init", "fetch", "rev-parse", "ls-tree"]
    for _, env in run.calls:
        assert env == _git_env(parent, git_dir)


def test_the_lock_fetch_and_read_pass_exactly_the_same_env_as_the_skill_fetch(
    tmp_path: Path, parent: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def answer(argv: list[str]) -> subprocess.CompletedProcess[bytes]:
        out = LOCK.encode() if "show" in argv else b""
        return subprocess.CompletedProcess(argv, 0, out, b"")

    run = Recorder(answer)
    monkeypatch.setattr(subprocess, "run", run)
    git_dir = venvs.fetch(tmp_path / "venvs", "plc-0003", "https://example.invalid/r", "b/x")
    assert venvs.lock_of(git_dir, "hub") == LOCK
    assert run.git_verbs() == ["init", "fetch", "show"]
    assert run.calls[1][0][-4:] == ["--no-tags", "--", "https://example.invalid/r", "b/x"]
    for _, env in run.calls:
        assert env == _git_env(parent, git_dir)


def _build(tmp_path: Path) -> Path:
    return venvs.build(tmp_path / "venvs", "plc-0003", "hub", LOCK, tmp_path / "clone")


def _venv_layout(argv: list[str]) -> subprocess.CompletedProcess[bytes]:
    """`-m venv` makes the venv's layout; anything else succeeds."""
    if argv[1:3] == ["-m", "venv"]:
        fresh = Path(argv[3])
        (fresh / "bin").mkdir(parents=True)
        (fresh / "bin" / "python").touch()
        (fresh / "lib" / "python3.13" / "site-packages").mkdir(parents=True)
    return subprocess.CompletedProcess(argv, 0, b"", b"")


def test_venv_and_pip_pass_exactly_the_network_list_with_all_proxy(
    tmp_path: Path, parent: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """pip's list is the fetch's for its lock, all_proxy and ALL_PROXY included (they were
    missing before tsk-x4vdrp4452x0); less GIT_SSL_CAINFO and GIT_SSL_CAPATH, which only git
    reads."""
    run = Recorder(_venv_layout)
    monkeypatch.setattr(subprocess, "run", run)
    _build(tmp_path)
    [(make, make_env), (pip, pip_env)] = run.calls
    assert make[1:3] == ["-m", "venv"] and pip[1:4] == ["-m", "pip", "install"]
    assert make_env == pip_env == _pip_env(parent, PIP_NAMES)
    assert {"all_proxy", "ALL_PROXY"} <= set(pip_env)
    assert not {"GIT_SSL_CAINFO", "GIT_SSL_CAPATH"} & set(pip_env)


# The line a failed call leaves: the last line of what it wrote to stderr, stripped as a whole,
# at most 200 characters, after "<program> exited <code>: ".
STDERR_CASES = [
    pytest.param(b"", "", id="empty"),
    pytest.param(b"\n  \n", "", id="blank"),
    pytest.param(b"fatal: one\n", "fatal: one", id="one-line"),
    pytest.param(b"warning: a\nhint: b\nfatal: c\n\n", "fatal: c", id="multi-line"),
    pytest.param(b"fatal: a\n  hint: b  \n\n", "  hint: b", id="last-line-keeps-its-indent"),
    pytest.param(b"x" * 300 + b"\n", "x" * 200, id="long-line"),
    pytest.param(b"first\n" + b"y" * 250, "y" * 200, id="long-last-line-no-newline"),
    pytest.param(b"bad \xff byte\n", "bad � byte", id="not-utf-8"),
]


def _failing(code: int, stderr: bytes) -> Any:
    def answer(argv: list[str]) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(argv, code, b"", stderr)

    return answer


@pytest.mark.parametrize(("stderr", "last"), STDERR_CASES)
def test_a_failed_skill_fetch_says_its_last_stderr_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stderr: bytes, last: str
) -> None:
    monkeypatch.setattr(subprocess, "run", Recorder(_failing(128, stderr)))
    with pytest.raises(skills.Unavailable) as caught:
        skills._fetch(tmp_path / "fetch", "https://example.invalid/ktw", COMMIT,
                      "skills/keep-the-why", tmp_path / "into")  # fmt: skip
    assert str(caught.value) == f"git init exited 128: {last}"


@pytest.mark.parametrize(("stderr", "last"), STDERR_CASES)
def test_a_failed_lock_fetch_says_its_last_stderr_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stderr: bytes, last: str
) -> None:
    def answer(argv: list[str]) -> subprocess.CompletedProcess[bytes]:
        code = 128 if "fetch" in argv else 0
        return subprocess.CompletedProcess(argv, code, b"", stderr)

    monkeypatch.setattr(subprocess, "run", Recorder(answer))
    with pytest.raises(venvs.Unavailable) as caught:
        venvs.fetch(tmp_path / "venvs", "plc-0003", "https://example.invalid/r", None)
    assert str(caught.value) == f"git fetch exited 128: {last}"


@pytest.mark.parametrize(("stderr", "last"), STDERR_CASES)
def test_a_failed_pip_says_its_last_stderr_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stderr: bytes, last: str
) -> None:
    def answer(argv: list[str]) -> subprocess.CompletedProcess[bytes]:
        if argv[1:3] == ["-m", "venv"]:
            return _venv_layout(argv)
        return subprocess.CompletedProcess(argv, 2, b"", stderr)

    monkeypatch.setattr(subprocess, "run", Recorder(answer))
    with pytest.raises(venvs.Unavailable) as caught:
        _build(tmp_path)
    assert str(caught.value) == f"python exited 2: {last}"


def test_a_call_that_cannot_start_or_times_out_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(argv: list[str], **_: object) -> Any:
        raise OSError(8, "Exec format error")

    monkeypatch.setattr(subprocess, "run", refuse)
    with pytest.raises(skills.Unavailable) as skill:
        skills._fetch(tmp_path / "a", "https://example.invalid/ktw", COMMIT,
                      "skills/keep-the-why", tmp_path / "into")  # fmt: skip
    assert str(skill.value) == "git init failed: [Errno 8] Exec format error"
    with pytest.raises(venvs.Unavailable) as lock:
        venvs.fetch(tmp_path / "venvs", "plc-0003", "https://example.invalid/r", None)
    assert str(lock.value) == "git init failed: [Errno 8] Exec format error"

    def slow(argv: list[str], **kwargs: object) -> Any:
        if argv[1:3] == ["-m", "venv"]:
            return _venv_layout(argv)
        raise subprocess.TimeoutExpired(argv, float(kwargs["timeout"]))  # type: ignore[arg-type]

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(venvs.Unavailable) as pip:
        venvs.build(tmp_path / "venvs", "plc-0003", "hub", LOCK, tmp_path / "clone")
    assert str(pip.value).startswith("python failed: Command '[")
    assert str(pip.value).endswith(f"' timed out after {venvs.PIP_TIMEOUT}.0 seconds")
