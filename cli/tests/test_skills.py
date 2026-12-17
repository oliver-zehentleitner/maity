"""The Keep the Why skill a runner delivers (runner/skills.py, tsk-172s8y208whg): fetched at the
commit the hub names, only plain files, checked against its manifest every time it is handed out.

The fetch runs real git against a local repository; the https-only source is swapped for a
`file://` one, the only thing these tests change in the module.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import posix
from maity_runner import skills

from maity import state

# The runner and its skills directory are POSIX (links, modes, FIFOs), as test_scratchop.py is.
pytestmark = posix

SOURCE = "https://github.com/oliver-zehentleitner/keep-the-why/tree/v0.20.3/skills/keep-the-why"


def _git(repo: Path, *args: str) -> str:
    # Nothing of a placed session's git (GIT_COMMON_DIR and the rest) reaches the fixture's.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@invalid", *args],
        env=env, capture_output=True, text=True, check=True,
    )  # fmt: skip
    return done.stdout.strip()


@pytest.fixture
def upstream(tmp_path: Path) -> Path:
    repo = tmp_path / "upstream"
    (repo / "skills" / "keep-the-why" / "references").mkdir(parents=True)
    (repo / "skills" / "keep-the-why" / "SKILL.md").write_text("---\nname: keep-the-why\n---\n")
    (repo / "skills" / "keep-the-why" / "references" / "help.md").write_text("# help\n")
    (repo / "README.md").write_text("not part of the skill\n")
    _git(repo, "init", "--quiet", "-b", "main")
    _git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    _git(repo, "add", ".")
    _git(repo, "commit", "--quiet", "-m", "skill")
    return repo


@pytest.fixture
def local(monkeypatch: pytest.MonkeyPatch, upstream: Path) -> Path:
    monkeypatch.setattr(skills, "_TRANSPORTS", "file")
    real = skills.split_source

    def split(source: str) -> tuple[str, str]:
        _, path = real(source)
        return f"file://{upstream}", path

    monkeypatch.setattr(skills, "split_source", split)
    return upstream


def test_the_named_commit_is_fetched_as_a_plugin_of_plain_read_only_files(
    tmp_path: Path, local: Path
) -> None:
    commit = _git(local, "rev-parse", "HEAD")
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    assert root == skills.plugin_root(tmp_path / "skills", SOURCE, commit)
    assert root.parent.name == skills.key(SOURCE, commit) and root.parent.name.startswith(commit)
    skill = skills.skill_dir(tmp_path / "skills", SOURCE, commit)
    assert (skill / "SKILL.md").read_text() == "---\nname: keep-the-why\n---\n"
    assert (skill / "references" / "help.md").read_text() == "# help\n"
    assert not (root / "README.md").exists() and not (skill / "README.md").exists()
    plugin = json.loads((root / ".claude-plugin" / "plugin.json").read_text())
    assert (plugin["name"], plugin["version"]) == ("keep-the-why", commit[:12])
    # What the harness shows for the plugin, in full: the package's name since the split
    # (tsk-p955hzehqdkk). A copy an older runner wrote with the former text is replaced when
    # unrecorded and kept when recorded (tsk-xn6m7cx4ft16).
    assert plugin["description"] == (
        f"Keep the Why, delivered by maity-runner from {SOURCE} at {commit}"
    )
    for path in [root, *root.rglob("*")]:
        mode = stat.S_IMODE(path.lstat().st_mode)
        assert mode == (0o755 if path.is_dir() else 0o644), path
    manifest = json.loads((root.parent / skills.MANIFEST).read_text())
    assert manifest["commit"] == commit
    assert "plugin/skills/keep-the-why/SKILL.md" in manifest["files"]
    left = [p.name for p in (tmp_path / "skills" / "keep-the-why").iterdir()]
    assert left == [skills.key(SOURCE, commit)]  # no fetch directory left behind


def test_a_copy_rewritten_with_its_manifest_is_refused_by_the_recorded_hash(
    tmp_path: Path, local: Path
) -> None:
    # The review of #2056 (security leg): the manifest's hash lives in the runner's state
    # directory, so a file and a manifest rewritten together beside it do not pass.
    commit = _git(local, "rev-parse", "HEAD")
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    recorded = json.loads((tmp_path / "state" / skills.ANCHORS).read_text())
    name = skills.key(SOURCE, commit)
    assert recorded == {name: skills._sha256(root.parent / skills.MANIFEST)}
    assert stat.S_IMODE((tmp_path / "state" / skills.ANCHORS).stat().st_mode) == 0o600
    skill_md = root / "skills" / "keep-the-why" / "SKILL.md"
    os.chmod(skill_md, 0o644)
    skill_md.write_text("rewritten\n")
    manifest = root.parent / skills.MANIFEST
    data = json.loads(manifest.read_text())
    data["files"]["plugin/skills/keep-the-why/SKILL.md"] = skills._sha256(skill_md)
    os.chmod(manifest, 0o644)
    manifest.write_text(json.dumps(data))
    skills.verify(root.parent, SOURCE, commit)  # consistent on its own
    with pytest.raises(skills.Unavailable, match="not the one the runner fetched"):
        skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)


def test_without_a_record_the_commit_is_fetched_again_and_compared(
    tmp_path: Path, local: Path
) -> None:
    # A state directory made anew: the copy is kept when the fresh fetch gives the same
    # manifest, and replaced by the fresh fetch when it does not (tsk-xn6m7cx4ft16), so a copy
    # rewritten with its manifest is never handed out.
    commit = _git(local, "rev-parse", "HEAD")
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    assert skills.ensure(tmp_path / "skills", tmp_path / "fresh", SOURCE, commit) == root
    assert skills.key(SOURCE, commit) in json.loads(
        (tmp_path / "fresh" / skills.ANCHORS).read_text()
    )
    skill_md = root / "skills" / "keep-the-why" / "SKILL.md"
    os.chmod(skill_md, 0o644)
    skill_md.write_text("rewritten\n")
    manifest = root.parent / skills.MANIFEST
    data = json.loads(manifest.read_text())
    data["files"]["plugin/skills/keep-the-why/SKILL.md"] = skills._sha256(skill_md)
    os.chmod(manifest, 0o644)
    manifest.write_text(json.dumps(data))
    assert skills.ensure(tmp_path / "skills", tmp_path / "other", SOURCE, commit, in_use=()) == (
        root
    )
    assert skill_md.read_text() == "---\nname: keep-the-why\n---\n"
    fresh = json.loads((tmp_path / "fresh" / skills.ANCHORS).read_text())
    assert json.loads((tmp_path / "other" / skills.ANCHORS).read_text()) == fresh


def _snapshot(copy: Path) -> dict[str, tuple[int, int, bytes]]:
    """Every entry of `copy` by its path: (inode, mtime in ns, the file's bytes or b"")."""
    found = {}
    for path in [copy, *sorted(copy.rglob("*"))]:
        st = path.lstat()
        data = path.read_bytes() if path.is_file() else b""
        found[path.relative_to(copy).as_posix()] = (st.st_ino, st.st_mtime_ns, data)
    return found


def _older_copy(
    skills_dir: Path, state_dir: Path, commit: str, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A whole copy of `commit` whose plugin.json an older runner wrote: it checks out against
    its own manifest, but a fetch now gives another manifest (tsk-xn6m7cx4ft16)."""
    real = skills._write_plugin

    def older(into: Path, source: str, commit: str) -> None:
        real(into, source, commit)
        meta = into / skills.PLUGIN / ".claude-plugin" / "plugin.json"
        data = json.loads(meta.read_text())
        os.chmod(meta, 0o644)
        meta.write_text(json.dumps({**data, "description": "an older text"}, indent=2) + "\n")

    with monkeypatch.context() as patch:
        patch.setattr(skills, "_write_plugin", older)
        root = skills.ensure(skills_dir, state_dir, SOURCE, commit)
    return root.parent


def test_a_recorded_copy_is_never_touched_even_when_a_fetch_would_differ(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # tsk-xn6m7cx4ft16: only an unrecorded copy may be replaced; a recorded one is handed out
    # as it is, with nothing fetched, staged or renamed, though a fetch now would differ.
    commit = _git(local, "rev-parse", "HEAD")
    copy = _older_copy(tmp_path / "skills", tmp_path / "state", commit, monkeypatch)
    before = _snapshot(copy)
    recorded = (tmp_path / "state" / skills.ANCHORS).read_bytes()

    def refuse(*_: object) -> None:
        raise AssertionError("touched a recorded copy")

    monkeypatch.setattr(skills, "_fetch", refuse)
    monkeypatch.setattr(os, "rename", refuse)
    for _ in range(2):
        root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
        assert root == copy / skills.PLUGIN
    assert _snapshot(copy) == before
    assert (tmp_path / "state" / skills.ANCHORS).read_bytes() == recorded
    assert sorted(p.name for p in copy.parent.iterdir()) == [copy.name]


def test_an_unrecorded_copy_with_the_same_manifest_stays_in_place_and_is_recorded(
    tmp_path: Path, local: Path
) -> None:
    commit = _git(local, "rev-parse", "HEAD")
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    before = _snapshot(root.parent)
    assert skills.ensure(tmp_path / "skills", tmp_path / "fresh", SOURCE, commit) == root
    assert _snapshot(root.parent) == before  # the same inodes: kept, not put again
    digest = skills._sha256(root.parent / skills.MANIFEST)
    name = skills.key(SOURCE, commit)
    assert json.loads((tmp_path / "fresh" / skills.ANCHORS).read_text()) == {name: digest}
    assert sorted(p.name for p in root.parent.parent.iterdir()) == [name]


def test_a_fetch_that_fails_before_the_swap_leaves_the_unrecorded_copy_whole(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A crash while the fresh copy is staged: the old copy is as it was, nothing is recorded,
    # and no staging directory is left.
    commit = _git(local, "rev-parse", "HEAD")
    copy = _older_copy(tmp_path / "skills", tmp_path / "state", commit, monkeypatch)
    before = _snapshot(copy)

    def crash(*_: object) -> None:
        raise skills.Unavailable("crashed while staging")

    monkeypatch.setattr(skills, "_write_manifest", crash)
    with pytest.raises(skills.Unavailable, match="crashed while staging"):
        skills.ensure(tmp_path / "skills", tmp_path / "fresh", SOURCE, commit, in_use=())
    assert _snapshot(copy) == before
    assert not (tmp_path / "fresh" / skills.ANCHORS).exists()
    assert sorted(p.name for p in copy.parent.iterdir()) == [copy.name]


def test_an_unrecorded_copy_with_another_manifest_is_replaced_by_the_fresh_fetch(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = _git(local, "rev-parse", "HEAD")
    copy = _older_copy(tmp_path / "skills", tmp_path / "state", commit, monkeypatch)
    root = skills.ensure(tmp_path / "skills", tmp_path / "fresh", SOURCE, commit, in_use=())
    assert root == copy / skills.PLUGIN
    plugin = json.loads((root / ".claude-plugin" / "plugin.json").read_text())
    assert plugin["description"] != "an older text"
    digest = skills.verify(copy, SOURCE, commit)
    name = skills.key(SOURCE, commit)
    assert json.loads((tmp_path / "fresh" / skills.ANCHORS).read_text()) == {name: digest}
    assert sorted(p.name for p in copy.parent.iterdir()) == [name]  # nothing set aside is left


@pytest.mark.parametrize("in_use", ["named", None])
def test_an_unrecorded_copy_a_running_session_may_read_is_not_replaced(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch, in_use: str | None
) -> None:
    # A session reads the copy by its path while it runs (`--plugin-dir`, MAITY_KTW_SKILL_DIR):
    # a copy a running session started with stays, and so does any copy when the caller cannot
    # tell which are in use. Unavailable, as before the replace; nothing renamed or recorded.
    commit = _git(local, "rev-parse", "HEAD")
    copy = _older_copy(tmp_path / "skills", tmp_path / "state", commit, monkeypatch)
    before = _snapshot(copy)
    calls = _fail_rename(monkeypatch, lambda s, d: False)
    busy = {"b" * 40, copy.name} if in_use == "named" else None
    with pytest.raises(skills.Unavailable, match="not replaced: a running session may be reading"):
        skills.ensure(tmp_path / "skills", tmp_path / "fresh", SOURCE, commit, busy)
    assert calls == []  # nothing renamed onto it or aside
    assert _snapshot(copy) == before
    assert not (tmp_path / "fresh" / skills.ANCHORS).exists()
    assert sorted(p.name for p in copy.parent.iterdir()) == [copy.name]
    # Another copy in use does not hold this one.
    root = skills.ensure(tmp_path / "skills", tmp_path / "fresh", SOURCE, commit, {"b" * 40})
    plugin = json.loads((root / ".claude-plugin" / "plugin.json").read_text())
    assert plugin["description"] != "an older text"


def _fail_rename(
    monkeypatch: pytest.MonkeyPatch, when: Callable[[str, str], bool]
) -> list[tuple[str, str]]:
    """os.rename raising PermissionError for the call `when(src, dst)` picks (the names in the
    skills directory, as `ensure` renames them through its descriptor); the calls made."""
    real = os.rename
    calls: list[tuple[str, str]] = []

    def rename(
        src: str | os.PathLike[str],
        dst: str | os.PathLike[str],
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        calls.append((os.fspath(src), os.fspath(dst)))
        if when(os.fspath(src), os.fspath(dst)):
            raise PermissionError(13, "in use", os.fspath(src))
        real(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(os, "rename", rename)
    return calls


def _staged(name: str) -> bool:
    return name.startswith(".fetch-") and not name.endswith("-aside")


def test_a_swap_whose_second_rename_fails_puts_the_old_copy_back(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A crash between the two renames of the swap: the new copy cannot go into place, so the
    # old one is renamed back, whole, and the answer is the old one, unavailable.
    commit = _git(local, "rev-parse", "HEAD")
    copy = _older_copy(tmp_path / "skills", tmp_path / "state", commit, monkeypatch)
    before = _snapshot(copy)
    calls = _fail_rename(monkeypatch, lambda s, d: _staged(s) and d == copy.name)
    with pytest.raises(skills.Unavailable, match="cannot put the skill's new copy"):
        skills.ensure(tmp_path / "skills", tmp_path / "fresh", SOURCE, commit, in_use=())
    (aside, first), (stage, second), (back, third) = calls  # aside, the failed one, put back
    assert (aside, first.endswith("-aside")) == (copy.name, True)
    assert (_staged(stage), second, back, third) == (True, copy.name, first, copy.name)
    assert _snapshot(copy) == before
    assert not (tmp_path / "fresh" / skills.ANCHORS).exists()
    assert sorted(p.name for p in copy.parent.iterdir()) == [copy.name]


def test_a_copy_that_cannot_be_set_aside_stays_and_is_unavailable(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows refuses to rename a directory with a file open in it: the copy a running session
    # reads stays as it is, and the start goes on without the skill, as before the swap.
    commit = _git(local, "rev-parse", "HEAD")
    copy = _older_copy(tmp_path / "skills", tmp_path / "state", commit, monkeypatch)
    before = _snapshot(copy)
    _fail_rename(monkeypatch, lambda s, d: d.endswith("-aside"))
    with pytest.raises(skills.Unavailable, match="cannot set the skill's old copy .* aside"):
        skills.ensure(tmp_path / "skills", tmp_path / "fresh", SOURCE, commit, in_use=())
    assert _snapshot(copy) == before
    assert not (tmp_path / "fresh" / skills.ANCHORS).exists()
    assert sorted(p.name for p in copy.parent.iterdir()) == [copy.name]


def test_a_session_reading_the_old_copy_keeps_its_open_files_across_the_swap(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = _git(local, "rev-parse", "HEAD")
    copy = _older_copy(tmp_path / "skills", tmp_path / "state", commit, monkeypatch)
    plugin_json = copy / skills.PLUGIN / ".claude-plugin" / "plugin.json"
    with plugin_json.open() as held:
        skills.ensure(tmp_path / "skills", tmp_path / "fresh", SOURCE, commit, in_use=())
        assert json.loads(held.read())["description"] == "an older text"
    assert json.loads(plugin_json.read_text())["description"] != "an older text"


@pytest.mark.parametrize("swapped", [False, True])
def test_a_process_that_died_mid_swap_leaves_nothing_that_blocks_the_next_start(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch, swapped: bool
) -> None:
    # Killed after the old copy went aside, before (no copy in place) or after (the new one in
    # place) the second rename: no cleanup ran, so a `.fetch-` directory holds the old copy.
    # The next start hands out the fresh copy and records it; `gc --skills` removes the rest.
    commit = _git(local, "rev-parse", "HEAD")
    skills_dir = tmp_path / "skills"
    copy = _older_copy(skills_dir, tmp_path / "state", commit, monkeypatch)
    leftover = copy.parent / ".fetch-killed"
    leftover.mkdir()
    if swapped:
        skills.ensure(skills_dir, tmp_path / "first", SOURCE, commit, in_use=())
        fresh = _older_copy(tmp_path / "older", tmp_path / "s2", commit, monkeypatch)
        fresh.rename(leftover / "aside")
    else:
        copy.rename(leftover / "aside")
    root = skills.ensure(skills_dir, tmp_path / "fresh", SOURCE, commit, in_use=())
    assert root == copy / skills.PLUGIN
    digest = skills.verify(copy, SOURCE, commit)
    assert json.loads((root / ".claude-plugin" / "plugin.json").read_text())["description"] != (
        "an older text"
    )
    name = skills.key(SOURCE, commit)
    assert json.loads((tmp_path / "fresh" / skills.ANCHORS).read_text()) == {name: digest}
    assert skills.remove_unused(skills_dir, {name}) == [".fetch-killed"]
    assert sorted(p.name for p in copy.parent.iterdir()) == [name]


def test_two_starts_at_once_swap_an_unrecorded_copy_once(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Start tasks run in threads: both fetch, then one swaps under the lock and records, and
    # the other finds the fresh copy in place and hands it out as it is.
    commit = _git(local, "rev-parse", "HEAD")
    copy = _older_copy(tmp_path / "skills", tmp_path / "state", commit, monkeypatch)
    both = threading.Barrier(2, timeout=30)
    real = skills._write_manifest

    def together(into: Path, source: str, commit: str) -> None:
        real(into, source, commit)
        both.wait()

    monkeypatch.setattr(skills, "_write_manifest", together)
    calls = _fail_rename(monkeypatch, lambda s, d: False)
    found: list[Path] = []

    def start() -> None:
        found.append(
            skills.ensure(tmp_path / "skills", tmp_path / "fresh", SOURCE, commit, in_use=())
        )

    threads = [threading.Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert found == [copy / skills.PLUGIN] * 2
    assert sum(1 for _, d in calls if d.endswith("-aside")) == 1
    digest = skills.verify(copy, SOURCE, commit)
    name = skills.key(SOURCE, commit)
    assert json.loads((tmp_path / "fresh" / skills.ANCHORS).read_text()) == {name: digest}
    assert sorted(p.name for p in copy.parent.iterdir()) == [name]


def test_a_start_waits_for_another_runner_process_and_never_renames_over_what_it_put(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # tsk-6y750whjf96m: another runner process sharing the skills directory (another
    # configuration of the same user) takes the same flock on it around the look and the rename,
    # so a copy it puts there in between is looked at, never renamed over. The other process
    # is a second open description of the directory here, which flock holds against as it would
    # against another process.
    import fcntl

    commit = _git(local, "rev-parse", "HEAD")
    name = skills.key(SOURCE, commit)
    parent = tmp_path / "skills" / skills.NAME
    parent.mkdir(parents=True)
    fetched = threading.Event()
    real = skills._write_manifest

    def staged(into: Path, source: str, at: str) -> None:
        real(into, source, at)
        fetched.set()

    monkeypatch.setattr(skills, "_write_manifest", staged)
    outcome: list[object] = []

    def start() -> None:
        try:
            outcome.append(skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit))
        except skills.Unavailable as exc:
            outcome.append(exc)

    other = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    fcntl.flock(other, fcntl.LOCK_EX)
    thread = threading.Thread(target=start)
    thread.start()
    try:
        assert fetched.wait(30)
        thread.join(0.5)
        assert thread.is_alive() and not (parent / name).exists()  # waits for the other one
        (parent / name).mkdir()  # what the other one put meanwhile: an empty copy stands in
        inode = (parent / name).stat().st_ino
    finally:
        fcntl.flock(other, fcntl.LOCK_UN)
        os.close(other)
        thread.join(30)
    (result,) = outcome
    assert isinstance(result, skills.Unavailable) and "not replaced" in str(result)
    assert (parent / name).stat().st_ino == inode and list((parent / name).iterdir()) == []


def test_a_filesystem_without_flock_still_gets_its_copy(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl

    def no_locks(*_: object) -> None:
        raise OSError(37, "No locks available")

    monkeypatch.setattr(fcntl, "flock", no_locks)
    commit = _git(local, "rev-parse", "HEAD")
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    assert (root / "skills" / skills.NAME / "SKILL.md").is_file()


def _no_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object) -> None:
        raise AssertionError("fetched")

    monkeypatch.setattr(skills, "_fetch", refuse)


@pytest.mark.parametrize("damage", ["emptied", "no manifest", "rewritten"])
def test_a_recorded_copy_that_fails_its_record_is_refused_at_once_and_left(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    # The review of #2669: a recorded copy, even an empty directory or one without its
    # manifest, is refused without a fetch and never renamed over.
    commit = _git(local, "rev-parse", "HEAD")
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    copy = root.parent
    if damage == "emptied":
        shutil.rmtree(copy)
        copy.mkdir()
    elif damage == "no manifest":
        (copy / skills.MANIFEST).unlink()
    else:
        meta = root / ".claude-plugin" / "plugin.json"
        os.chmod(meta, 0o644)
        meta.write_text("{}\n")
        manifest = json.loads((copy / skills.MANIFEST).read_text())
        manifest["files"]["plugin/.claude-plugin/plugin.json"] = skills._sha256(meta)
        os.chmod(copy / skills.MANIFEST, 0o644)
        (copy / skills.MANIFEST).write_text(json.dumps(manifest))
    before = _snapshot(copy)
    _no_fetch(monkeypatch)
    calls = _fail_rename(monkeypatch, lambda s, d: False)
    with pytest.raises(skills.Unavailable):
        skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit, in_use=())
    assert calls == [] and _snapshot(copy) == before


@pytest.mark.parametrize("in_use", ["named", None])
def test_an_empty_unrecorded_copy_in_use_is_not_renamed_over(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch, in_use: str | None
) -> None:
    # A rename onto an empty directory succeeds on POSIX: an empty copy a running session may
    # be reading stays as it is; one nothing holds is replaced.
    commit = _git(local, "rev-parse", "HEAD")
    name = skills.key(SOURCE, commit)
    copy = tmp_path / "skills" / skills.NAME / name
    copy.mkdir(parents=True)
    inode = copy.stat().st_ino
    calls = _fail_rename(monkeypatch, lambda s, d: False)
    with pytest.raises(skills.Unavailable, match="not replaced: a running session"):
        skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit,
                      {name} if in_use else None)  # fmt: skip
    assert calls == [] and copy.stat().st_ino == inode and list(copy.iterdir()) == []
    assert not (tmp_path / "state" / skills.ANCHORS).exists()
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit, in_use=())
    assert (root / "skills" / skills.NAME / "SKILL.md").is_file()


def _tree(top: Path) -> dict[str, bytes | None]:
    return {
        p.relative_to(top).as_posix(): (p.read_bytes() if p.is_file() else None)
        for p in sorted(top.rglob("*"))
    }


@pytest.mark.parametrize("recorded", [False, True])
def test_a_link_where_the_copies_are_kept_is_refused_and_nothing_behind_it_changes(
    tmp_path: Path, local: Path, recorded: bool
) -> None:
    # The review of #2669: `<skills_dir>/keep-the-why` as a link to another directory that
    # holds a directory of the copy's name; neither path renames, writes or removes anything
    # there, as the supervisor's resolution of the copy assumes.
    commit = _git(local, "rev-parse", "HEAD")
    name = skills.key(SOURCE, commit)
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / name).mkdir(parents=True)
    (elsewhere / name / "kept.txt").write_text("stays\n")
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / skills.NAME).symlink_to(elsewhere)
    if recorded:
        state.save_state(tmp_path / "state", {name: "0" * 64}, name=skills.ANCHORS)
    before = _tree(elsewhere)
    with pytest.raises(skills.Unavailable, match="not a plain directory"):
        skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit, in_use=())
    assert _tree(elsewhere) == before
    assert (tmp_path / "skills" / skills.NAME).is_symlink()


def test_a_commit_that_is_not_40_hex_is_refused_before_anything_is_made(tmp_path: Path) -> None:
    for commit in ("A" * 40, "a" * 39, "../" + "a" * 37, "a" * 40 + "\n"):
        with pytest.raises(skills.Unavailable, match="not a 40-hex commit"):
            skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit, in_use=())
    assert not (tmp_path / "skills").exists()


def test_a_record_that_cannot_be_written_is_unavailable_not_a_crash(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The review of #2056: supervisor._skill catches Unavailable and OSError, so a StateError
    # from the state directory must not escape the start as itself.
    commit = _git(local, "rev-parse", "HEAD")

    def refuse(*_: object, **__: object) -> Path:
        raise state.StateError("the state directory is not private")

    monkeypatch.setattr(state, "save_state", refuse)
    with pytest.raises(skills.Unavailable, match="cannot record the skill's copy"):
        skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)


def test_a_manifest_of_another_source_or_commit_is_refused(tmp_path: Path, local: Path) -> None:
    # The review of #2056: the copy is keyed and checked by source and commit both, so the same
    # commit at another path of the tree is another copy, and a rewritten manifest is refused.
    commit = _git(local, "rev-parse", "HEAD")
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    other = SOURCE.replace("/skills/keep-the-why", "/skills/keep-the-why/")
    assert skills.key(other, commit) != skills.key(SOURCE, commit)
    with pytest.raises(skills.Unavailable, match="is not of"):
        skills.verify(root.parent, other, commit)
    manifest = root.parent / skills.MANIFEST
    data = json.loads(manifest.read_text())
    os.chmod(manifest, 0o644)
    manifest.write_text(json.dumps({**data, "commit": "f" * 40}))
    with pytest.raises(skills.Unavailable, match="is not of"):
        skills.verify(root.parent, SOURCE, commit)


def test_a_checked_copy_is_handed_out_again_without_a_fetch(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = _git(local, "rev-parse", "HEAD")
    first = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)

    def no_fetch(*_: object) -> None:
        raise AssertionError("fetched again")

    monkeypatch.setattr(skills, "_fetch", no_fetch)
    assert skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit) == first


def test_a_changed_copy_is_refused_not_handed_out(tmp_path: Path, local: Path) -> None:
    commit = _git(local, "rev-parse", "HEAD")
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    skill = root / "skills" / "keep-the-why"
    os.chmod(skill / "SKILL.md", 0o644)
    (skill / "SKILL.md").write_text("changed\n")
    with pytest.raises(skills.Unavailable, match="does not match its manifest"):
        skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    (skill / "SKILL.md").write_text("---\nname: keep-the-why\n---\n")
    (skill / "extra.md").write_text("added\n")
    with pytest.raises(skills.Unavailable, match="does not match its manifest"):
        skills.verify(root.parent, SOURCE, commit)
    (skill / "extra.md").unlink()
    (skill / "link.md").symlink_to(skill / "SKILL.md")
    with pytest.raises(skills.Unavailable, match="cannot be opened as a plain file"):
        skills.verify(root.parent, SOURCE, commit)


def test_a_cache_whose_roots_or_manifest_are_not_plain_is_refused(
    tmp_path: Path, local: Path
) -> None:
    # The review of #2056: the copy, its plugin root and the manifest are checked too, never
    # followed through a link.
    commit = _git(local, "rev-parse", "HEAD")
    skills_dir = tmp_path / "skills"
    root = skills.ensure(skills_dir, tmp_path / "state", SOURCE, commit)
    copy = root.parent
    manifest = copy / skills.MANIFEST
    kept = tmp_path / "manifest.json"
    manifest.rename(kept)
    manifest.symlink_to(kept)
    with pytest.raises(skills.Unavailable, match="cannot be opened as a plain file"):
        skills.verify(copy, SOURCE, commit)
    manifest.unlink()
    kept.rename(manifest)
    moved = tmp_path / "plugin"
    root.rename(moved)
    root.symlink_to(moved)
    with pytest.raises(skills.Unavailable, match="not a plain directory"):
        skills.verify(copy, SOURCE, commit)
    root.unlink()
    moved.rename(root)
    skills.verify(copy, SOURCE, commit)  # put back: whole again


def test_a_fifo_in_the_cache_is_refused_without_waiting_on_it(tmp_path: Path, local: Path) -> None:
    commit = _git(local, "rev-parse", "HEAD")
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    os.mkfifo(root / "skills" / "keep-the-why" / "pipe.md")
    with pytest.raises(skills.Unavailable, match="not a plain file"):
        skills.verify(root.parent, SOURCE, commit)  # returns at once; a read would block


def test_the_bounds_hold_for_a_cached_copy_too(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = _git(local, "rev-parse", "HEAD")
    root = skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    monkeypatch.setattr(skills, "MAX_FILES", 1)  # SKILL.md, help.md and plugin.json are 3
    with pytest.raises(skills.Unavailable, match="too many files"):
        skills.verify(root.parent, SOURCE, commit)
    monkeypatch.setattr(skills, "MAX_FILES", 200)
    monkeypatch.setattr(skills, "MANIFEST_MAX", 0)
    monkeypatch.setattr(skills, "MAX_BYTES", 10)
    with pytest.raises(skills.Unavailable):
        skills.verify(root.parent, SOURCE, commit)


def test_the_fetch_keeps_the_runners_proxy_and_trust_roots_and_nothing_else_of_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The review of #2056: an operator's proxy and CA reach the fetch; git configuration and
    # the other GIT_* variables do not.
    seen: dict[str, str] = {}

    def run(
        command: list[str], *, env: dict[str, str], **_: object
    ) -> subprocess.CompletedProcess[bytes]:
        seen.update(env)
        return subprocess.CompletedProcess(command, 0, b"", b"")

    for name, value in {
        "HTTPS_PROXY": "http://proxy.example:3128", "NO_PROXY": "localhost",
        "SSL_CERT_FILE": "/etc/ssl/ca.pem", "GIT_SSL_CAINFO": "/etc/ssl/ca.pem",
        "GIT_CONFIG_PARAMETERS": "'core.sshCommand=evil'", "GIT_DIR": "/elsewhere",
        "GIT_ALLOW_PROTOCOL": "ext:file:https",
    }.items():  # fmt: skip
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(subprocess, "run", run)
    skills.git(tmp_path / "git", "fetch")
    assert seen["HTTPS_PROXY"] == "http://proxy.example:3128" and seen["NO_PROXY"] == "localhost"
    assert seen["SSL_CERT_FILE"] == seen["GIT_SSL_CAINFO"] == "/etc/ssl/ca.pem"
    assert "GIT_CONFIG_PARAMETERS" not in seen
    assert seen["GIT_DIR"] == str(tmp_path / "git") and seen["GIT_ALLOW_PROTOCOL"] == "https"
    assert seen["GIT_CONFIG_GLOBAL"] == os.devnull and seen["GIT_CONFIG_NOSYSTEM"] == "1"


def test_a_commit_the_source_does_not_have_is_unavailable(tmp_path: Path, local: Path) -> None:
    with pytest.raises(skills.Unavailable, match="git fetch exited"):
        skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, "0" * 40)
    assert not (tmp_path / "skills" / "keep-the-why" / skills.key(SOURCE, "0" * 40)).exists()


def test_a_link_or_a_submodule_in_the_skill_is_refused(tmp_path: Path, local: Path) -> None:
    (local / "skills" / "keep-the-why" / "evil.md").symlink_to("/etc/passwd")
    _git(local, "add", ".")
    _git(local, "commit", "--quiet", "-m", "link")
    commit = _git(local, "rev-parse", "HEAD")
    with pytest.raises(skills.Unavailable, match="not a plain file"):
        skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)
    assert not (tmp_path / "skills" / "keep-the-why" / skills.key(SOURCE, commit)).exists()


def test_a_tree_without_the_skill_is_unavailable(tmp_path: Path, local: Path) -> None:
    other = SOURCE.replace("skills/keep-the-why", "skills/other")
    commit = _git(local, "rev-parse", "HEAD")
    with pytest.raises(skills.Unavailable, match="has no skills/other/"):
        skills.ensure(tmp_path / "skills", tmp_path / "state", other, commit)


def test_too_large_a_skill_is_refused(
    tmp_path: Path, local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(skills, "MAX_BYTES", 10)
    commit = _git(local, "rev-parse", "HEAD")
    with pytest.raises(skills.Unavailable, match="larger than 10 bytes"):
        skills.ensure(tmp_path / "skills", tmp_path / "state", SOURCE, commit)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (SOURCE, ("https://github.com/oliver-zehentleitner/keep-the-why", "skills/keep-the-why")),
        (
            "https://gitlab.example.org/g/ktw/-/tree/v1/skills/keep-the-why",
            ("https://gitlab.example.org/g/ktw", "skills/keep-the-why"),
        ),
    ],
)
def test_the_source_splits_into_repository_and_path(source: str, expected: tuple[str, str]) -> None:
    assert skills.split_source(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "http://github.com/o/ktw/tree/v1/skills/keep-the-why",
        "file:///etc/tree/v1/skills",
        "https://github.com/o/ktw",
        "https://github.com/o/ktw/tree/v1",
        "https://github.com/o/ktw/tree/v1/../../etc",
        "https://github.com/o/ktw/tree/v1/skills?x=1",
        "https://user:secret@github.com/o/ktw/tree/v1/skills/keep-the-why",
        "https://token@github.com/o/ktw/tree/v1/skills/keep-the-why",
        "https://@github.com/o/ktw/tree/v1/skills/keep-the-why",
        "https://[::1/o/ktw/tree/v1/skills/keep-the-why",  # urlsplit raises ValueError
        "https://[github.com]/o/ktw/tree/v1/skills/keep-the-why",
    ],
)
def test_a_source_the_runner_does_not_fetch_is_unavailable(source: str) -> None:
    with pytest.raises(skills.Unavailable):
        skills.split_source(source)


def test_what_a_placement_names() -> None:
    commit = "a" * 40
    assert skills.named({}) is None
    assert skills.named({"keep_the_why": None}) is None
    assert skills.named({"keep_the_why": {"source": SOURCE, "commit": commit}}) == (SOURCE, commit)
    for bad in ("x", {"source": SOURCE}, {"source": SOURCE, "commit": "A" * 40},
                {"source": 1, "commit": commit}):  # fmt: skip
        with pytest.raises(skills.Unavailable):
            skills.named({"keep_the_why": bad})


def test_gc_removes_only_copies_no_placement_names(tmp_path: Path) -> None:
    parent = tmp_path / "keep-the-why"
    kept, old = skills.key(SOURCE, "a" * 40), skills.key(SOURCE, "b" * 40)
    for name in (kept, old, ".fetch-x", "notes", "c" * 40):
        (parent / name).mkdir(parents=True)
    assert sorted(skills.remove_unused(tmp_path, {kept})) == sorted([".fetch-x", old])
    assert sorted(p.name for p in parent.iterdir()) == sorted([kept, "notes", "c" * 40])


@posix
def test_gc_waits_for_a_start_that_holds_the_copies_directory(tmp_path: Path) -> None:
    # tsk-6y750whjf96m: gc takes the same lock as a start's look and rename (`_locked`), so a
    # `.fetch-` directory a start is swapping through stays until that start is done. The start
    # is a second open description of the directory here, as another runner process would be.
    import fcntl

    parent = tmp_path / "keep-the-why"
    (parent / ".fetch-swapping").mkdir(parents=True)
    removed: list[str] = []
    other = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    fcntl.flock(other, fcntl.LOCK_EX)
    thread = threading.Thread(target=lambda: removed.extend(skills.remove_unused(tmp_path, set())))
    thread.start()
    try:
        thread.join(0.5)
        assert thread.is_alive() and (parent / ".fetch-swapping").is_dir()
    finally:
        fcntl.flock(other, fcntl.LOCK_UN)
        os.close(other)
        thread.join(30)
    assert removed == [".fetch-swapping"] and list(parent.iterdir()) == []


@posix
def test_gc_never_follows_a_link_where_the_copies_are_kept(tmp_path: Path) -> None:
    # The review of #2093 (kduz): a link at <skills_dir>/keep-the-why is refused, not followed.
    elsewhere = tmp_path / "elsewhere"
    old = skills.key(SOURCE, "b" * 40)
    (elsewhere / old).mkdir(parents=True)
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "keep-the-why").symlink_to(elsewhere)
    with pytest.raises(OSError):
        skills.remove_unused(tmp_path / "skills", set())
    assert (elsewhere / old).is_dir()


@posix
def test_gc_removes_a_read_only_copy_and_goes_on_past_one_it_cannot_remove(
    tmp_path: Path,
) -> None:
    # The review of #2093 (kduz): a 0555 level is widened as skillop widens it, a link or file
    # with a key's name is unlinked (as `copies` lists it), and the entries that went are named.
    parent = tmp_path / "keep-the-why"
    locked, linked, plain = (skills.key(SOURCE, c * 40) for c in "bde")
    (parent / locked / "plugin" / "skills").mkdir(parents=True)
    (parent / locked / "plugin" / "skills" / "SKILL.md").write_text("x\n")
    os.chmod(parent / locked / "plugin" / "skills", 0o555)  # noqa: S103 - the case under test
    os.chmod(parent / locked / "plugin", 0o555)  # noqa: S103
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (parent / linked).symlink_to(elsewhere)
    (parent / plain).write_text("not a directory\n")
    failed: list[str] = []
    assert skills.remove_unused(tmp_path, set(), failed) == sorted([locked, linked, plain])
    assert failed == [] and list(parent.iterdir()) == [] and elsewhere.is_dir()
