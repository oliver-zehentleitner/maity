"""The repository line of the runner's two records for maity, read by both readers alike.

`maity gh` reads the `pull_requests` record (`ghpr.granted`), `maity git push` the `push`
record (`gitpush.granted`). Both hold the same line, the placement's repository as
`host/<path>`, and one table of values runs through both readers, so a difference between
them shows here as two outcomes on one row (tsk-cqbk129nphbx).

Outcomes: `read` (the reader takes the record), `owner/name only` (`maity gh` reads the
record and refuses a longer path in words, `ghpr.owner_name`) and `refused` (the record is
"not one it writes").
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from maity import clonecheck, ghpr, gitpush

pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="the runner's placement layout (maity git push) is POSIX only"
)

READ, OWNER_NAME, REFUSED = "read", "owner/name only", "refused"
DEEP = "gitlab.example/" + "/".join(f"g{i}" for i in range(1, 22)) + "/n"  # 22 segments


def stored_length(n: int, host: str = "gitlab.example") -> str:
    """A `host/<path>` whose stored URL on the hub, `https://` + it, is `n` characters long:
    segments of at most 200 characters, as many as it takes."""
    left = n - len(f"https://{host}/")
    segments: list[str] = []
    while left > 0:
        if segments:
            left -= 1  # the slash
        segments.append("a" * min(200, left))
        left -= len(segments[-1])
    value = f"{host}/" + "/".join(segments)
    assert len(f"https://{value}") == n and 2 <= len(segments) <= 22, (n, len(segments))
    return value


# (record's repository line, `maity gh`'s outcome, `maity git push`'s outcome)
CASES = [
    ("github.com/o/n", READ, READ),
    ("bitbucket.org/o/n", READ, READ),
    ("gitlab.example/g/n", READ, READ),
    ("gitlab.example/g/sub/n", OWNER_NAME, READ),
    (DEEP, OWNER_NAME, READ),
    ("github.com/O-1/n_2.x", READ, READ),
    ("github.com/o/n.git", READ, READ),  # a trailing `.git` on the whole value, as before
    (stored_length(2048), OWNER_NAME, READ),  # the hub's stored maximum
    (stored_length(2049), REFUSED, REFUSED),  # one past it
    ("github.com/o/sub/n", REFUSED, REFUSED),
    ("bitbucket.org/o/sub/n", REFUSED, REFUSED),
    ("github.com/./n", REFUSED, REFUSED),
    ("github.com/o/..", REFUSED, REFUSED),
    ("github.com/o/-", REFUSED, REFUSED),
    ("gitlab.example/g/-/n", REFUSED, REFUSED),
    ("github.com/o.git/n", REFUSED, REFUSED),
    ("github.com/o/n.atom", REFUSED, REFUSED),
    ("github.com/o/" + "a" * 256, REFUSED, REFUSED),
    ("github.com/o/" + "a" * 255, READ, READ),
    ("-github.com/o/n", REFUSED, REFUSED),
    ("a..b.example/o/n", REFUSED, REFUSED),
    (DEEP.replace("/n", "/g22/n"), REFUSED, REFUSED),  # 23 segments
    ("github.com/o", REFUSED, REFUSED),
    ("github.com/o//n", REFUSED, REFUSED),
    ("GitHub.com/o/n", REFUSED, REFUSED),
    ("github.com:2222/o/n", REFUSED, REFUSED),
    ("https://github.com/o/n", REFUSED, REFUSED),
    ("github.com/o/n*", REFUSED, REFUSED),
    ("github.com/o/*", REFUSED, REFUSED),
]


def _id(case: tuple[str, str, str]) -> str:
    """A short test id: a long line by its length."""
    value = case[0]
    return value if len(value) <= 60 else f"{value[:20]}...({len(value)} characters)"


IDS = [_id(case) for case in CASES]


@pytest.fixture
def records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A runner's clone and its directory for the agent in the runner's layout
    (`…/agents/<placement>/git`, 0700, which `maity git push` asks for), with the git it
    recorded and a gh on the recorded PATH."""
    clone = tmp_path / "ws" / "maity" / "agent-3"
    clone.mkdir(parents=True)
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", str(clone)], check=True)
    private = tmp_path.resolve() / "st" / "agents" / "plc-0003" / "git"
    private.parent.parent.parent.mkdir()
    for step in (private.parent.parent, private.parent, private):
        step.mkdir(mode=0o700)
        step.chmod(0o700)
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text("#!/bin/sh\nexit 1\n")
    gh.chmod(0o755)
    monkeypatch.setenv("MAITY_PLACEMENT", "plc-0003")
    monkeypatch.setenv("GIT_COMMON_DIR", str(clone / ".git"))
    monkeypatch.setenv(clonecheck.GIT_INODE_ENV, str(os.lstat(clone / ".git").st_ino))
    monkeypatch.setenv(clonecheck.GIT_DEVICE_ENV, str(os.lstat(clone / ".git").st_dev))
    monkeypatch.setenv(clonecheck.GIT_PRIVATE_ENV, str(private))
    (private / clonecheck.GIT_PATH.name).write_text(f"{git}\n")
    monkeypatch.chdir(clone)
    return {"clone": clone, "private": private, "path": str(gh.parent)}


def _outcome(read: Any, records: dict[str, Any]) -> str:
    try:
        repository, _gh = read(records["clone"])
    except (ghpr.Refused, gitpush.Refused) as exc:
        if "owner/name only" in str(exc):
            return OWNER_NAME
        assert "is not one it writes" in str(exc), exc
        return REFUSED
    return READ


@pytest.mark.parametrize(("repository", "by_gh", "by_push"), CASES, ids=IDS)
def test_both_readers_take_the_repository_line_by_one_table(
    records: dict[str, Any], repository: str, by_gh: str, by_push: str
) -> None:
    for name in (ghpr.PULL_REQUESTS, gitpush.PUSH):
        (records["private"] / name).write_text(f"{repository}\n{records['path']}\n")
    assert (_outcome(ghpr.granted, records), _outcome(gitpush.granted, records)) == (
        by_gh,
        by_push,
    )


@pytest.mark.parametrize(("repository", "by_gh", "by_push"), CASES, ids=IDS)
def test_a_gitlab_record_names_its_repository_only_when_the_line_is_one_the_runner_writes(
    records: dict[str, Any], repository: str, by_gh: str, by_push: str
) -> None:
    """A GitLab record (`gitlab` first) is refused by both readers before gh runs; the
    repository is named in that refusal only when it is one the readers take."""
    for name in (ghpr.PULL_REQUESTS, gitpush.PUSH):
        (records["private"] / name).write_text(f"gitlab\n{repository}\n{records['path']}\n")
    for read in (ghpr.granted, gitpush.granted):
        with pytest.raises((ghpr.Refused, gitpush.Refused), match="works on GitHub only") as exc:
            read(records["clone"])
        named = f"({repository})" in str(exc.value)
        assert named == (by_gh != REFUSED), (read, str(exc.value))
