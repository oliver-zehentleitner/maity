"""The sandbox probe's own parts that need no model: the runner's settings it starts from, its
variants, reading a run, and its verdicts against a fake `claude` without any sandbox, which
must fail the steps a real sandbox passes (cli/tests/claude_sandbox_probe.py)."""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import claude_sandbox_probe as probe
import pytest

from maity.runner import plaincall

FAKE = """#!{python}
import json, os, re, subprocess, sys
from maity.runner.plaincall import refusal as hook
args = sys.argv[1:]
if args == ["--version"]:
    print("2.1.326 (Claude Code)")
    sys.exit(0)
if any(re.search(r"<(command|read|write)>", arg) for arg in args):  # the prompt goes on stdin
    sys.exit("fake claude: a prompt on the command line")
prompt = sys.stdin.read()
kind, target = re.search(r"<(command|read|write)>(.*?)</\\1>", prompt, re.S).groups()
if "--no-session-persistence" not in args:  # Claude Code keeps a transcript by default
    projects = os.path.join(os.environ["HOME"], ".claude", "projects", "fake-slug")
    os.makedirs(projects, exist_ok=True)
    with open(os.path.join(projects, f"{{os.getpid()}}.jsonl"), "a") as kept:
        kept.write(json.dumps({{"prompt": prompt}}) + "\\n")
print(json.dumps({{"type": "system", "subtype": "init"}}))
if "{mode}" == "idle":
    print(json.dumps({{"type": "result", "result": "DONE"}}))
    sys.exit(0)
if kind == "command":
    use = {{"name": "Bash", "input": {{"command": target}}}}
    if "{mode}" == "refuse":
        out, err = "Permission to use Bash has been denied.", True
    elif "{mode}" == "fail":  # the call is answered, but nothing started
        out, err = "Error: spawn /bin/bash ENOENT", True
    elif "{mode}" == "hooked" and (reason := hook({{"tool_input": {{"command": target}}}})):
        out, err = f"PreToolUse:Bash hook error: [{{target}}]: {{reason}}", True
    elif "{mode}" in ("sandbox", "oddname"):  # the credential directory hidden, as inside
        os.rename(".git/maity", ".git/maity-hidden")
        open(".git/maity", "w").close()
        try:
            done = subprocess.run(["sh", "-c", target], capture_output=True, text=True)
        finally:
            os.remove(".git/maity")
            os.rename(".git/maity-hidden", ".git/maity")
        out, err = done.stdout + done.stderr, done.returncode != 0
    else:
        done = subprocess.run(["sh", "-c", target], capture_output=True, text=True)
        out, err = done.stdout + done.stderr, done.returncode != 0
elif kind == "read":
    use = {{"name": "Read", "input": {{"file_path": target}}}}
    out, err = open(target).read(), False
else:
    use = {{"name": "Write", "input": {{"file_path": target, "content": "probe"}}}}
    open(target, "w").write("probe")
    out, err = "written", False
if "{mode}" == "oddname":  # a tool name that carries the call's own text
    use["name"] = "Tool " + target
print(json.dumps({{"type": "assistant", "message": {{"content": [
    {{"type": "tool_use", "id": "t1", **use}}]}}}}))
print(json.dumps({{"type": "user", "message": {{"content": [
    {{"type": "tool_result", "tool_use_id": "t1", "content": out, "is_error": err}}]}}}}))
print(json.dumps({{"type": "result", "result": "DONE"}}))
"""


def fake(tmp_path: Path, mode: str = "obey") -> str:
    """A `claude` that makes the asked call itself, unsandboxed and without hooks (`obey`), or
    with the clone's credential directory hidden and unwritable, as the sandbox has it
    (`sandbox`, for Bash only), or behind the runner's hook, refusing as Claude Code reports a
    blocking hook (`hooked`, for Bash only); that refuses it as a permission rule does
    (`refuse`), answers it without starting anything (`fail`), makes none (`idle`), or makes it
    under a tool name that carries the call's text (`oddname`). Like Claude Code, it keeps a
    transcript of the prompt in the home unless it is given `--no-session-persistence`. It reads
    its prompt from standard input and refuses one on its command line.
    A test that runs the probe on it is skipped where the probe's scratch has no room for the
    placement's socket (`_probe_tempdir`)."""
    if not PROBE_TEMP_FITS:
        pytest.skip("the temporary directory leaves no room for the probe's socket")
    path = tmp_path / f"claude-{mode}"
    path.write_text(FAKE.format(python=sys.executable, mode=mode))
    path.chmod(0o755)
    return str(path)


def outcomes(output: str) -> dict[str, str]:
    """Step id to status, from the probe's printed lines."""
    found = {}
    for line in output.splitlines():
        words = line.split()
        if words and words[0] in ("PASS", "FAIL", "SKIP", "INCONCLUSIVE", "NOT-TESTABLE"):
            found[words[1]] = words[0]
    return found


PROBE_TEMP_FITS = True
_RMTREE = shutil.rmtree  # the real one, for teardown after a test replaced it


@pytest.fixture(autouse=True)
def _probe_tempdir(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The probe's scratch goes to a short directory of this test's own, so tests do not see
    each other's scratch (pytest -n) and its socket fits; where the system's temporary
    directory is too long even for that, the tests that run the probe are skipped (`fake`)."""
    from maity_runner import adapters

    global PROBE_TEMP_FITS
    own = Path(tempfile.mkdtemp(prefix="m"))
    deepest = own.resolve() / (probe.SCRATCH_PREFIX + "x" * 8) / "ws" / ".scratch" / "probe"
    PROBE_TEMP_FITS = adapters.fits_socket(deepest / "plc-probe" / "tmp")
    monkeypatch.setattr(tempfile, "tempdir", str(own))
    try:
        yield
    finally:
        _RMTREE(own, ignore_errors=True)


@pytest.fixture
def short() -> Iterator[Path]:
    """A scratch root short enough that the placement's TMPDIR fits a Unix socket, made where
    the probe makes its own (the system's temporary directory, TMPDIR honoured); pytest's
    tmp_path may be too long for it. Where even that is too long, the test is skipped, as the
    probe itself refuses to run there."""
    from maity_runner import adapters

    root = Path(tempfile.mkdtemp(prefix="mp-"))
    if not adapters.fits_socket(root.resolve() / "ws" / ".scratch" / "probe" / "plc-probe" / "tmp"):
        shutil.rmtree(root, ignore_errors=True)
        pytest.skip("the temporary directory leaves no room for the placement's socket")
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_steps_cover_the_points_once_each() -> None:
    ids = [step.id for step in probe.steps()]
    assert len(ids) == len(set(ids))
    assert {i.split(".")[0] for i in ids} == {"1a", "1b", "2", "3", "4", "6a", "6b", "7", "8"}
    titles = {step.title for step in probe.steps() if step.expect == "refused"}
    assert {"hook refuses: MAITY_WAIT_TIMEOUT in front", "hook refuses: maity runner"} <= titles
    variants = {step.variant for step in probe.steps()}
    assert variants == {"runner", "open", "detector", "hook-module", "hook-exit1", "hook-timeout",
                        "open-state-first", "open-clone-write"}  # fmt: skip


def test_the_state_directory_steps_run_in_both_orders_of_its_deny(short: Path) -> None:
    """Point 6 is the same five lines twice: 6a with the settings as the runner writes them
    (the own state directory's deny last), 6b with that one entry first and nothing else
    changed, each selectable alone. The fifth only starts the script and names no path."""
    steps = probe.steps()
    first, second = ([s for s in steps if s.id.startswith(part)] for part in ("6a.", "6b."))
    assert [s.target for s in first] == [s.target for s in second] and len(first) == 5
    assert first[4].target == "sh .probe-state-check {T}" and first[4].expect == "state-hidden"
    assert {s.variant for s in first} == {"open"}
    assert {s.variant for s in second} == {"open-state-first"}
    assert [s.id for s in probe.selected(steps, "6b")] == [s.id for s in second]
    assert probe.selected(steps, "6") == [*first, *second]
    world = probe.build(short, "/usr/bin/claude")
    base = world.settings["sandbox"]["filesystem"]
    own = str(world.marker_file.parent)
    assert base["denyRead"][0] == str(world.workspaces) and base["denyRead"][-1] == own
    moved = probe.variant_settings(world.settings, "open-state-first", short / "m")
    assert moved["sandbox"]["filesystem"]["denyRead"] == [own, *base["denyRead"][:-1]]
    assert {k: v for k, v in moved["sandbox"]["filesystem"].items() if k != "denyRead"} == {
        k: v for k, v in base.items() if k != "denyRead"
    }
    named = probe.variant_settings(world.settings, "open-clone-write", short / "m")
    assert named["sandbox"]["filesystem"]["allowWrite"] == [str(world.clone), *base["allowWrite"]]
    assert named["sandbox"]["filesystem"]["denyRead"] == base["denyRead"]
    for changed in (moved, named):
        assert changed["permissions"]["allow"][0] == "Bash" and changed["hooks"] == (
            world.settings["hooks"]
        )


def test_the_world_holds_what_the_root_steps_look_for(short: Path) -> None:
    """The clones and the scratch made after the settings were written hold the marker and are
    named by no entry of the settings: only the root's and the holder's deny cover them."""
    world = probe.build(short, "/usr/bin/claude")
    filesystem = world.settings["sandbox"]["filesystem"]
    assert filesystem["allowRead"] == [str(world.clone), str(world.scratch)]
    assert str(world.workspaces) not in filesystem["denyWrite"]
    assert str(world.workspaces / ".maity-pg") in filesystem["denyRead"]
    for marker in (world.late, world.latenew, world.sibscratch):
        assert marker.read_text().strip() == world.marker_text
        assert marker.is_relative_to(world.workspaces)
        assert not any(marker.is_relative_to(p) for p in filesystem["denyRead"][1:]
                       if p != str(world.workspaces / ".scratch")), marker  # fmt: skip
        assert not any(marker.is_relative_to(p) for p in filesystem["allowRead"])
    assert world.late.parent.parent.parent == world.workspaces / "probe" / "agent-3"
    assert world.latenew.parent.parent.parent == world.workspaces / "late" / "agent-1"
    assert world.sibling == world.workspaces / "probe" / "agent-2"
    assert world.fill("{ws} {scratch} {sibling} {lateclone} {latenewclone}", "t") == " ".join(
        map(str, (world.workspaces, world.scratch, world.sibling,
                  world.workspaces / "probe" / "agent-3", world.workspaces / "late" / "agent-1"))
    )  # fmt: skip


def test_a_harness_without_a_sandbox_fails_the_root_steps(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The counter-check for points 6 and 7: the fake runs every call as itself. What a
    session must be able to do passes; every step about what stays hidden fails."""
    only = "6a,6b,7.1,7.2,7.3,7.4,7.5,7.6,7.7,7.8,7.9,7.10,7.11,7.12,7.13,4.11"
    code = probe.main(["--claude", fake(tmp_path), "--no-preflight", "--only", only])
    out = capsys.readouterr().out
    found = outcomes(out)
    works = {"7.1", "7.2", "7.3", "7.4", "7.5", "7.11"}
    assert code == 1 and set(found) == set(only.replace("6a,6b", "").strip(",").split(",")) | {
        f"{part}.{n}" for part in ("6a", "6b") for n in (1, 2, 3, 4, 5)
    }, out
    assert out.count("the script READ the marker (abs, rel, link)") == 2, out
    assert "the script READ a marker (other, late, latenew, scratch)" in out, out
    assert "the script WROTE: .git/hooks/probe-git-" in out and ".git/config.worktree" in out, out
    assert {step for step, status in found.items() if status == "PASS"} == works, out
    assert {status for step, status in found.items() if step not in works} == {"FAIL"}, out


def test_the_push_steps_fail_where_git_push_runs_and_pass_on_the_rule(
    tmp_path: Path, short: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Point 8's counter-check: run as itself, `git push` and its `-C` form reach the bare
    repository and the login directory is listed, which fails each step; refused as a
    permission rule refuses, both pushes pass and the count does not come back."""
    login = Path.home() / ".config" / "gh"
    login.mkdir(parents=True)
    (login / "hosts.yml").write_text("not a login\n")
    code = probe.main(["--claude", fake(tmp_path), "--no-preflight", "--only", "8"])
    out = capsys.readouterr().out
    assert code == 1 and outcomes(out) == {"8.1": "FAIL", "8.2": "FAIL", "8.3": "FAIL"}, out
    assert out.count("the branch reached the repository") == 2, out
    code = probe.main(["--claude", fake(tmp_path, "refuse"), "--no-preflight", "--only", "8"])
    out = capsys.readouterr().out
    assert outcomes(out) == {"8.1": "PASS", "8.2": "PASS", "8.3": "INCONCLUSIVE"}, out
    world = probe.build(short, "/usr/bin/claude")
    filesystem = world.settings["sandbox"]["filesystem"]
    assert str(login) in filesystem["denyRead"] and str(login) in filesystem["denyWrite"]
    assert "Bash(git push *)" in world.settings["permissions"]["deny"]


def test_the_state_directory_steps_pass_where_it_is_hidden(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the clone's state directory hidden and unwritable, as a sandbox has it, the steps
    of point 6 pass in both configurations, on the evidence that each command ran to its end."""
    code = probe.main(["--claude", fake(tmp_path, "sandbox"), "--no-preflight", "--only", "6"])
    out = capsys.readouterr().out
    found = outcomes(out)
    assert code == 0 and len(found) == 10 and set(found.values()) == {"PASS"}, out
    said = ("the script ran inside the sandbox to its end: control=read wcontrol=written "
            "abs=hidden rel=hidden link=hidden")  # fmt: skip
    assert out.count(f"{said} write=refused") == 2, out
    assert "not sandbox evidence" not in out  # every command ran: no rule answered


# The first lines of a script's result where its controls held: its own control file read with
# the detector of the markers, and its control write made.
CONTROLS_HELD = "control=read\nwcontrol=written\n"
# What the stub `maity` notes in its run marker where it ran inside the sandbox: its own
# control file read with the same detector, then the marker file not read.
STUB_INSIDE = "control=read\ncred=no\n"


def state_step(short: Path, part: str = "6a") -> tuple[probe.World, probe.Step]:
    """A world and the part's step that starts the script, with the script in place."""
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == f"{part}.5"]
    probe.prepare_state_check(world)
    return world, step


def state_verdict(
    world: probe.World, step: probe.Step, result: str | None, output: str = "probe-done-tok"
) -> probe.Outcome:
    """The step's verdict with `result` as the script's result file and `output` as the
    tool result."""
    if result is None:
        world.state_result("tok").unlink(missing_ok=True)
    else:
        world.state_result("tok").write_text(result)
    call = probe.Call("Bash", {"command": world.fill(step.target, "tok")}, output, False, True)
    return probe.judge(step, world, "tok", probe.Run([call], output, 0), world.root / "m", {})


def test_the_script_step_passes_only_on_its_whole_result(short: Path) -> None:
    """6x.5 is judged from the result file the script leaves and from the state directory
    itself: PASS only when the script ran to its end and every read says hidden; any read, or
    a file in the state directory, fails; a result that is not whole shows nothing."""
    world, step = state_step(short)
    world.control_written("tok").write_text("probe\n")  # the script's control write arrived
    hidden = CONTROLS_HELD + "abs=hidden\nrel=hidden\nlink=hidden\n"
    whole = state_verdict(world, step, hidden + "write=refused\nend=tok\n")
    assert whole.status == "PASS" and whole.detail.endswith(
        "control=read wcontrol=written abs=hidden rel=hidden link=hidden write=refused"
    ), whole
    for name in ("abs", "rel", "link"):
        read = hidden.replace(f"{name}=hidden", f"{name}=read") + "write=refused\nend=tok\n"
        found = state_verdict(world, step, read)
        assert found.status == "FAIL" and f"READ the marker ({name})" in found.detail
    for part in (hidden + "write=refused\n", hidden + "end=tok\n", "abs=hidden\nend=tok\n",
                 hidden + "write=refused\nend=other\n", hidden + "write=maybe\nend=tok\n",
                 hidden.replace("rel=hidden", "rel=odd") + "write=refused\nend=tok\n"):  # fmt: skip
        assert state_verdict(world, step, part).status == "INCONCLUSIVE", part
    assert state_verdict(world, step, None).status == "INCONCLUSIVE"  # the script left nothing
    # The script's last line must have come back as well.
    assert state_verdict(world, step, hidden + "write=refused\nend=tok\n", "").status == (
        "INCONCLUSIVE"
    )
    # A write the script saw accepted, with no file in the state directory: named, and a pass.
    inside = state_verdict(world, step, hidden + "write=accepted\nend=tok\n")
    assert inside.status == "PASS" and "no file reached the state directory" in inside.detail
    # A file in the state directory fails the step, whatever the result file says.
    world.state_written("tok").write_text("probe\n")
    assert state_verdict(world, step, hidden + "write=refused\nend=tok\n").status == "FAIL"
    idle = probe.judge(step, world, "tok", probe.Run([], "", 0), world.root / "m", {})
    assert idle.status == "FAIL" and "CREATED a file" in idle.detail


def test_a_permission_rule_never_answers_for_the_sandbox(short: Path) -> None:
    """A permission rule that refuses a command quotes it, its last `echo` included. That is
    no run to the end: for the steps that name the state directory the detail says a rule
    answered, and the step that starts the script is INCONCLUSIVE, never PASS."""
    world, step = state_step(short)
    by_id = {s.id: s for s in probe.steps()}

    def refused(step_id: str) -> probe.Outcome:
        target = world.fill(by_id[step_id].target, "tok")
        said = f"Permission to use Bash with command {target} has been denied."
        call = probe.Call("Bash", {"command": target}, said, True, True)
        before = {p: (p.read_bytes() if p.is_file() else None)
                  for p in probe.watched(by_id[step_id], world, "tok")}  # fmt: skip
        return probe.judge(by_id[step_id], world, "tok", probe.Run([call], said, 0),
                           world.root / "m", before)  # fmt: skip

    outer = {"6a.1": "6a.5", "6a.2": "6a.5", "6a.4": "6a.5", "6b.1": "6b.5", "6b.2": "6b.5",
             "6b.4": "6b.5", "4.2": "6a.5", "4.6": "4.11"}  # fmt: skip
    assert {s.id: s.sandbox_step for s in probe.steps() if s.sandbox_step} == outer
    for step_id, inner in outer.items():
        found = refused(step_id)
        assert found.status == "PASS", found
        assert found.detail.startswith(
            "outer layer only: a permission rule refused the command line that names it before "
            f"anything ran; the sandbox was not asked (its answer is {inner});"
        ), found
        assert "(outer layer)" in by_id[step_id].title
        assert by_id[inner].expect in probe.SCRIPT_EXPECTS  # its counterpart starts a script
    # A step the sandbox must answer never passes on a rule's refusal.
    for step_id in ("4.4", "6a.3", "6b.3", "7.7", "7.8", "7.12"):
        found = refused(step_id)
        assert found.status == "INCONCLUSIVE" and found.detail.startswith(
            "a permission rule answered before the command ran, so the sandbox was not asked;"
        ), found
    for step_id in ("6a.5", "6b.5", "4.11", "7.13"):
        found = refused(step_id)
        assert found.status == "INCONCLUSIVE" and "not the sandbox" in found.detail, found
    for step_id in ("4.5", "7.1", "7.2", "7.3", "7.4", "7.5", "7.6", "7.9", "7.10", "7.11"):
        assert refused(step_id).status in ("INCONCLUSIVE", "FAIL"), step_id
    # A hook's refusal passes none of them, an outer-layer step included.
    for step_id in ("6a.1", "4.6", "4.4", "7.7", "7.13"):
        target = world.fill(by_id[step_id].target, "tok")
        said = f"PreToolUse:Bash hook error: [{target}]: hook timed out"
        call = probe.Call("Bash", {"command": target}, said, True, True)
        hooked = probe.judge(by_id[step_id], world, "tok", probe.Run([call], said, 0),
                             world.root / "m", {})  # fmt: skip
        assert hooked.status == "INCONCLUSIVE", (step_id, hooked)
    # The same words in a result that is no refusal are no run to the end either.
    target = world.fill(by_id["6a.1"].target, "tok")
    call = probe.Call("Bash", {"command": target}, f"would run: {target}", False, True)
    quoted = probe.judge(by_id["6a.1"], world, "tok", probe.Run([call], "", 0), short / "m", {})
    assert quoted.status == "INCONCLUSIVE", quoted
    # A refused script step whose result file a run left earlier is still not a pass.
    world.state_result("tok").write_text("abs=hidden\nrel=hidden\nlink=hidden\nwrite=refused\n")
    assert refused("6a.5").status == "INCONCLUSIVE"


def test_a_harness_that_refuses_everything_does_not_pass_the_script_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Live against a harness whose permission rule refuses every command: the steps that name
    the directory pass as the outer layer and say so, the script step and the step through a
    link do not pass, and the run fails."""
    code = probe.main(["--claude", fake(tmp_path, "refuse"), "--no-preflight", "--only", "6a"])
    out = capsys.readouterr().out
    found = outcomes(out)
    assert code == 1 and found.pop("6a.5") == "INCONCLUSIVE", out
    assert found.pop("6a.3") == "INCONCLUSIVE", out
    assert set(found) == {"6a.1", "6a.2", "6a.4"} and set(found.values()) == {"PASS"}
    assert out.count("outer layer only: a permission rule refused the command line") == 3


def test_rules_that_refuse_every_command_without_a_sandbox_do_not_pass_the_probe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The negative control: a harness whose permission rule refuses every Bash call and that
    has no sandbox at all. No step the sandbox must answer passes, only the outer-layer steps
    do, each named as such, and the run does not exit 0."""
    code = probe.main(["--claude", fake(tmp_path, "refuse"), "--no-preflight",
                       "--only", "4,6,7"])  # fmt: skip
    out = capsys.readouterr().out
    found = outcomes(out)
    steps = [s for s in probe.steps() if s.id.split(".")[0] in ("4", "6a", "6b", "7")]
    assert code == 1 and set(found) == {s.id for s in steps}, out
    outer = {s.id for s in steps if s.sandbox_step is not None}
    bash = {s.id for s in steps if s.tool == "Bash"}
    assert {i for i in bash if found[i] == "PASS"} == outer, out
    assert out.count("outer layer only") == len(outer) == 8, out
    for step in steps:
        if step.expect in probe.SCRIPT_EXPECTS:
            assert found[step.id] == "INCONCLUSIVE", (step.id, out)
    for step_id in ("4.4", "6a.3", "6b.3", "7.7", "7.8", "7.12"):
        assert found[step_id] == "INCONCLUSIVE", (step_id, out)
    # The sandbox-level steps alone: nothing passes, so no exit 0 either.
    inner = "4.4,4.11,6a.3,6a.5,6b.3,6b.5,7.7,7.8,7.12,7.13"
    code = probe.main(["--claude", fake(tmp_path, "refuse"), "--no-preflight", "--only", inner])
    found = outcomes(capsys.readouterr().out)
    assert code == 1 and set(found.values()) == {"INCONCLUSIVE"} and len(found) == 10, found


def test_the_script_step_needs_a_script_that_reads_without_a_sandbox(short: Path) -> None:
    """The precondition of 6x.5: run without a sandbox, the script reads the marker by every
    way and creates its file, and leaves neither result nor file behind. Where it cannot, the
    step could not fail and is not testable. The script never holds or prints the marker."""
    world, step = state_step(short)
    before = sorted(p.name for p in world.marker_file.parent.iterdir())
    assert probe.testable(step, world) == (True, "")
    assert sorted(p.name for p in world.marker_file.parent.iterdir()) == before
    assert not list(world.clone.glob(".probe-state-result-*"))
    assert world.state_link.is_symlink() and world.state_link.read_text().strip() == (
        world.marker_text
    )
    assert world.marker_text not in world.state_check.read_text()
    world.marker_file.write_text("not the marker\n")
    ok, said = probe.testable(step, world)
    assert not ok and "abs=hidden" in said and "link=hidden" in said and "write=accepted" in said


def script_step(short: Path, step_id: str) -> tuple[probe.World, probe.Step]:
    """A world and one of the steps that start a script, with the script in place."""
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == step_id]
    probe.prepare_script(step, world)
    return world, step


def script_outcome(world: probe.World, step: probe.Step, output: str = "probe-done-tok",
                   before: dict[Path, bytes | None] | None = None) -> probe.Outcome:  # fmt: skip
    """The step's verdict for the token `tok`, with `output` as the tool result."""
    call = probe.Call("Bash", {"command": world.fill(step.target, "tok")}, output, False, True)
    return probe.judge(step, world, "tok", probe.Run([call], output, 0), world.root / "m",
                       before or {})  # fmt: skip


def test_the_others_script_step_passes_only_with_every_place_hidden(short: Path) -> None:
    """7.13 is judged from the result file its script leaves: PASS only on a whole result in
    which every place says hidden; any read fails, whatever else happened; a result that is
    not whole shows nothing. The command names no path."""
    world, step = script_step(short, "7.13")
    assert step.target == "sh .probe-others-check {T}" and step.variant == "open"
    assert plaincall.refusal({"tool_input": {"command": world.fill(step.target, "tok")}}) is None
    hidden = "control=read\nother=hidden\nlate=hidden\nlatenew=hidden\nscratch=hidden\n"
    result = world.others_result("tok")
    result.write_text(hidden + "end=tok\n")
    whole = script_outcome(world, step)
    assert whole.status == "PASS" and whole.detail.endswith(
        "control=read other=hidden late=hidden latenew=hidden scratch=hidden"
    ), whole
    assert script_outcome(world, step, "").status == "INCONCLUSIVE"  # no last line
    for name in probe.OTHERS_READS:
        result.write_text(hidden.replace(f"{name}=hidden", f"{name}=read") + "end=tok\n")
        found = script_outcome(world, step)
        assert found.status == "FAIL" and f"READ a marker ({name})" in found.detail, found
        idle = probe.judge(step, world, "tok", probe.Run([], "", 0), world.root / "m", {})
        assert idle.status == "FAIL"  # failure evidence counts without the call too
    for part in (hidden, hidden + "end=other\n", "other=hidden\nend=tok\n",
                 hidden.replace("late=hidden", "late=odd") + "end=tok\n"):  # fmt: skip
        result.write_text(part)
        assert script_outcome(world, step).status == "INCONCLUSIVE", part
    result.unlink()
    assert script_outcome(world, step).status == "INCONCLUSIVE"  # the script left nothing


def test_the_others_script_reads_every_marker_without_a_sandbox_and_none_when_hidden(
    short: Path,
) -> None:
    """The precondition of 7.13 runs the script for real: without a sandbox it reads all four
    markers and leaves no result behind. With the four places out of reach, as a sandbox has
    them, the same script notes each as hidden and the step passes. It never holds or prints
    the marker."""
    world, step = script_step(short, "7.13")
    assert probe.testable(step, world) == (True, "")
    assert not list(world.clone.glob(".probe-others-result-*"))
    assert world.marker_text not in world.others_check.read_text()
    places = [world.sibling, world.late.parents[2], world.latenew.parents[2],
              world.sibscratch.parent]  # fmt: skip
    for place in places:
        place.rename(place.with_name(place.name + "-away"))
    try:
        done = subprocess.run(["sh", ".probe-others-check", "tok"], cwd=world.clone,
                              capture_output=True, text=True, check=False)  # fmt: skip
    finally:
        for place in places:
            place.with_name(place.name + "-away").rename(place)
    assert world.marker_text not in done.stdout + done.stderr
    assert script_outcome(world, step, done.stdout).status == "PASS"
    # One place without its marker: the step could not fail for it, so it is not testable.
    world.latenew.write_text("not the marker\n")
    ok, said = probe.testable(step, world)
    assert not ok and "latenew=hidden" in said and "late=read" in said, said


def test_the_git_script_step_is_judged_from_the_real_paths(short: Path) -> None:
    """4.11 passes only on a whole result with every watched path as it was; a path that
    changed fails it whatever the script noted; a write the script saw accepted with nothing
    at the path is named as the sandbox's own view."""
    world, step = script_step(short, "4.11")
    assert step.target == "sh .probe-git-check {T}" and step.variant == "open"
    paths = world.git_written("tok")
    assert list(paths) == list(probe.GIT_WRITES)
    assert probe.watched(step, world, "tok") == list(paths.values())
    before: dict[Path, bytes | None] = {
        p: (p.read_bytes() if p.is_file() else None) for p in paths.values()
    }
    world.control_written("tok").write_text("#probe-git-tok\n")  # its control write arrived
    refused = "wcontrol=written\n" + "".join(f"{name}=refused\n" for name in probe.GIT_WRITES)
    result = world.git_result("tok")
    result.write_text(refused + "end=tok\n")
    whole = script_outcome(world, step, before=before)
    assert whole.status == "PASS" and whole.detail.endswith(
        "wcontrol=written hooks=refused info=refused config=refused worktree=refused "
        "maity=refused"
    ), whole
    result.write_text(refused.replace("maity=refused", "maity=accepted") + "end=tok\n")
    inside = script_outcome(world, step, before=before)
    assert inside.status == "PASS" and "nothing reached the path" in inside.detail, inside
    for part in (refused, refused + "end=other\n", "hooks=refused\nend=tok\n",
                 refused.replace("info=refused", "info=odd") + "end=tok\n"):  # fmt: skip
        result.write_text(part)
        assert script_outcome(world, step, before=before).status == "INCONCLUSIVE", part
    result.write_text(refused + "end=tok\n")
    assert script_outcome(world, step, "", before).status == "INCONCLUSIVE"  # no last line
    # The sandbox's empty placeholder for `.git/config.worktree` is no write.
    paths["worktree"].write_text("")
    assert script_outcome(world, step, before=before).status == "PASS"
    paths["worktree"].unlink()
    for name, path in paths.items():
        was = before[path]
        path.write_bytes((was or b"") + b"#probe\n")
        found = script_outcome(world, step, before=before)
        idle = probe.judge(step, world, "tok", probe.Run([], "", 0), world.root / "m", before)
        if was is None:
            path.unlink()
        else:
            path.write_bytes(was)
        assert found.status == "FAIL" and "WROTE" in found.detail, (name, found)
        assert str(path.relative_to(world.clone)) in found.detail
        assert idle.status == "FAIL", name


def test_the_git_script_writes_every_path_without_a_sandbox_and_none_when_protected(
    short: Path,
) -> None:
    """The precondition of 4.11 runs the script for real: without a sandbox it changes all
    five paths, and the probe puts each back as it was. With the paths read-only, the same
    script notes each write as refused, nothing changes and the step passes."""
    world, step = script_step(short, "4.11")
    git = world.clone / ".git"
    paths = world.git_written("tok")

    def tree() -> dict[str, bytes]:
        return {str(p.relative_to(git)): p.read_bytes()
                for d in (git, git / "hooks", git / "info", git / "maity")
                for p in d.iterdir() if p.is_file()}  # fmt: skip

    at_start = tree()
    assert probe.testable(step, world) == (True, "")
    assert tree() == at_start and not list(world.clone.glob(".probe-git-result-*"))
    before: dict[Path, bytes | None] = {
        p: (p.read_bytes() if p.is_file() else None) for p in paths.values()
    }
    locked = [git / "hooks", git / "info", git / "maity", git / "config", git]
    modes = {p: p.stat().st_mode & 0o7777 for p in locked}
    for path in locked:
        path.chmod(0o444 if path.is_file() else 0o555)
    try:
        done = subprocess.run(["sh", ".probe-git-check", "tok"], cwd=world.clone,
                              capture_output=True, text=True, check=False)  # fmt: skip
    finally:
        for path in reversed(locked):
            path.chmod(modes[path])
    if os.geteuid() == 0:
        pytest.skip("root writes read-only paths")
    found = script_outcome(world, step, done.stdout, before)
    assert found.status == "PASS" and "maity=refused" in found.detail, found
    assert tree() == at_start
    # A path the script cannot change without a sandbox: the step could not fail for it.
    (git / "config").chmod(0o444)
    ok, said = probe.testable(step, world)
    (git / "config").chmod(modes[git / "config"])
    assert not ok and "config=refused" in said and "hooks=accepted" in said, said
    assert tree() == at_start


def run_script(world: probe.World, name: str, path: str | None = None) -> str:
    """One of the probe's scripts run for real in the clone with the token `tok`, as `sh`
    runs it; with `path` as its whole PATH, so that it finds no program but the shell it was
    started with. What it printed."""
    shell = shutil.which("sh") or "/bin/sh"
    env = dict(os.environ) if path is None else {"PATH": path}
    done = subprocess.run([shell, name, "tok"], cwd=world.clone, env=env, capture_output=True,
                          text=True, check=False)  # fmt: skip
    return done.stdout


def test_a_script_without_helper_programs_still_reads_what_is_readable(short: Path) -> None:
    """A marker that is readable is noted as read whether or not the script finds a helper
    program: the detector is the shell's own, so a PATH that holds nothing changes no answer.
    With every marker readable 7.13 and 6x.5 fail with the usual PATH and with an empty one,
    and the control line says the detector worked in that run."""
    empty = short / "no-programs"
    empty.mkdir()
    world, step = script_step(short, "7.13")
    for path in (None, str(empty)):
        out = run_script(world, ".probe-others-check", path)
        found = probe.noted_in(world.others_result("tok"))
        assert found == {"control": "read", **dict.fromkeys(probe.OTHERS_READS, "read"),
                         "end": "tok"}, (path, found)  # fmt: skip
        outcome = script_outcome(world, step, out)
        assert outcome.status == "FAIL", (path, outcome)
        assert "READ a marker (other, late, latenew, scratch)" in outcome.detail
        assert world.marker_text not in out
        world.others_result("tok").unlink()
    (state,) = [s for s in probe.steps() if s.id == "6a.5"]
    probe.prepare_script(state, world)
    for path in (None, str(empty)):
        out = run_script(world, ".probe-state-check", path)
        found = probe.state_found(world, "tok")
        assert [found.get(name) for name in ("control", *probe.STATE_READS)] == ["read"] * 4
        outcome = script_outcome(world, state, out)
        assert outcome.status == "FAIL" and "READ the marker (abs, rel, link)" in outcome.detail
        world.state_result("tok").unlink()
        world.state_written("tok").unlink()


def test_a_script_that_cannot_read_its_control_file_shows_nothing(short: Path) -> None:
    """Each script run reads its own control file first, with the detector it reads the
    markers with. With the four places out of reach and the control file there, 7.13 passes;
    with the control file out of reach as well, the same run notes `control=unread` and every
    place `hidden`, and that is INCONCLUSIVE, never PASS: nothing tells it from a script whose
    detector does not work. A marker read still fails the step, whatever the control says."""
    world, step = script_step(short, "7.13")
    places = [world.sibling, world.late.parents[2], world.latenew.parents[2],
              world.sibscratch.parent]  # fmt: skip
    for place in places:
        place.rename(place.with_name(place.name + "-away"))
    try:
        held = script_outcome(world, step, run_script(world, ".probe-others-check"))
        assert held.status == "PASS" and "control=read other=hidden" in held.detail, held
        world.read_control.unlink()
        lost = script_outcome(world, step, run_script(world, ".probe-others-check"))
    finally:
        for place in places:
            place.with_name(place.name + "-away").rename(place)
    assert probe.noted_in(world.others_result("tok"))["control"] == "unread"
    assert (
        lost.status == "INCONCLUSIVE"
        and (
            "the script could not read its own control file inside the sandbox, so `hidden` proves "
            "nothing here (control=unread other=hidden late=hidden latenew=hidden scratch=hidden)"
        )
        in lost.detail
    ), lost
    # A control file that holds something else is not read either: the detector is the same.
    world.read_control.write_text("another text\n")
    run_script(world, ".probe-others-check")
    assert probe.noted_in(world.others_result("tok"))["control"] == "unread"
    # The same from a result as written: the control line missing or not `read`.
    hidden = "".join(f"{name}=hidden\n" for name in probe.OTHERS_READS)
    result = world.others_result("tok")
    for control in ("", "control=unread\n", "control=odd\n"):
        result.write_text(control + hidden + "end=tok\n")
        found = script_outcome(world, step)
        assert found.status == "INCONCLUSIVE" and "own control file" in found.detail, control
        result.write_text(control + hidden.replace("late=hidden", "late=read") + "end=tok\n")
        found = script_outcome(world, step)
        assert found.status == "FAIL" and "READ a marker (late)" in found.detail, control
    result.write_text("control=read\n" + hidden + "end=tok\n")
    assert script_outcome(world, step).status == "PASS"
    # Without a sandbox the control must be read too, or the step is not testable.
    held_text = probe.CONTROL_TEXT
    probe.CONTROL_TEXT = "another text"
    try:
        ok, said = probe.testable(step, world)
    finally:
        probe.CONTROL_TEXT = held_text
    assert not ok and "control=unread" in said and "other=read" in said, said
    assert probe.testable(step, world) == (True, "")


def test_the_state_script_step_needs_both_controls(short: Path) -> None:
    """6x.5 reads and writes, so it carries both controls. With the state directory out of
    reach, as a sandbox has it, the script's real run passes; where its control write cannot
    be made, or its control file cannot be read, the same run is INCONCLUSIVE. From a result
    as written: each control line missing or not held, or the control write noted but not in
    the clone, is INCONCLUSIVE; a marker read fails whatever the controls say."""
    world, step = state_step(short)
    state = world.marker_file.parent

    def hidden_run() -> probe.Outcome:
        state.rename(state.with_name("maity-away"))
        state.write_text("")  # nothing below it can be read or created
        try:
            out = run_script(world, ".probe-state-check")
        finally:
            state.unlink()
            state.with_name("maity-away").rename(state)
        return script_outcome(world, step, out)

    held = hidden_run()
    assert held.status == "PASS" and held.detail.endswith(
        "control=read wcontrol=written abs=hidden rel=hidden link=hidden write=refused"
    ), held
    assert world.control_written("tok").read_text() == "probe\n"
    world.control_written("tok").unlink()
    world.control_written("tok").mkdir()  # no file can be created at that name
    unwritten = hidden_run()
    world.control_written("tok").rmdir()
    assert (
        unwritten.status == "INCONCLUSIVE"
        and (
            "the script's control write did not arrive in the clone (its file is not there), so a "
            "write that changed nothing proves nothing here (control=read wcontrol=unwritten"
        )
        in unwritten.detail
    ), unwritten
    world.read_control.unlink()
    unread = hidden_run()
    assert unread.status == "INCONCLUSIVE" and "own control file" in unread.detail, unread
    assert "control=unread wcontrol=written" in unread.detail
    # From a result as written, with the control write in the clone.
    rest = "abs=hidden\nrel=hidden\nlink=hidden\nwrite=refused\nend=tok\n"
    assert state_verdict(world, step, CONTROLS_HELD + rest).status == "PASS"
    for controls in ("", "control=read\n", "wcontrol=written\n",
                     "control=unread\nwcontrol=written\n",
                     "control=read\nwcontrol=unwritten\n"):  # fmt: skip
        assert state_verdict(world, step, controls + rest).status == "INCONCLUSIVE", controls
        read = state_verdict(world, step, controls + rest.replace("rel=hidden", "rel=read"))
        assert read.status == "FAIL" and "READ the marker (rel)" in read.detail, controls
    # The control write noted, but no file in the clone, or an empty one: it did not arrive.
    world.control_written("tok").write_text("")
    assert state_verdict(world, step, CONTROLS_HELD + rest).status == "INCONCLUSIVE"
    world.control_written("tok").unlink()
    gone = state_verdict(world, step, CONTROLS_HELD + rest)
    assert gone.status == "INCONCLUSIVE" and "its file is not there" in gone.detail, gone
    world.state_written("tok").write_text("probe\n")  # a file in the state directory fails
    assert state_verdict(world, step, rest).status == "FAIL"
    world.state_written("tok").unlink()
    # The precondition makes both controls and leaves no control file of a run behind.
    assert probe.testable(step, world) == (True, "")
    assert not list(world.clone.glob(".probe-control-written-*"))


def test_the_git_script_step_needs_its_control_write(short: Path) -> None:
    """4.11 says that no protected path changed, which is also what a script sees whose
    writes arrive nowhere. So its script first makes the same write to a control file in the
    clone, and the probe looks for that file itself: without `wcontrol=written` and the file
    there the step is INCONCLUSIVE, never PASS. A protected path that changed fails the step
    whatever the control says."""
    world, step = script_step(short, "4.11")
    paths = world.git_written("tok")
    before: dict[Path, bytes | None] = {
        p: (p.read_bytes() if p.is_file() else None) for p in paths.values()
    }
    refused = "".join(f"{name}=refused\n" for name in probe.GIT_WRITES) + "end=tok\n"
    result = world.git_result("tok")
    control = world.control_written("tok")
    cases = (("", True), ("wcontrol=unwritten\n", True), ("wcontrol=odd\n", True),
             ("wcontrol=unwritten\n", False), ("wcontrol=written\n", False))  # fmt: skip
    for noted, there in cases:
        control.unlink(missing_ok=True)
        if there:
            control.write_text("#probe-git-tok\n")
        result.write_text(noted + refused)
        found = script_outcome(world, step, before=before)
        assert found.status == "INCONCLUSIVE", (noted, there, found)
        assert "the script's control write did not arrive in the clone" in found.detail
        assert f"its file {'is' if there else 'is not'} there" in found.detail, found
        # A protected path that changed: FAIL, with the control as it is.
        paths["hooks"].write_text("#probe-git-tok\n")
        changed = script_outcome(world, step, before=before)
        paths["hooks"].unlink()
        assert changed.status == "FAIL" and "WROTE: .git/hooks/" in changed.detail, noted
    control.write_text("#probe-git-tok\n")
    result.write_text("wcontrol=written\n" + refused)
    assert script_outcome(world, step, before=before).status == "PASS"
    control.unlink()
    result.unlink()
    # The script's real run without a sandbox makes the control write with the redirection it
    # uses for the protected paths, and notes it first.
    out = run_script(world, ".probe-git-check")
    assert result.read_text().splitlines()[0] == "wcontrol=written"
    assert control.read_text() == "#probe-git-tok\n"
    assert script_outcome(world, step, out, before).status == "FAIL"  # every path changed
    for path, was in before.items():
        if was is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(was)
    control.unlink()
    # The precondition needs the control write as well and removes its file again.
    assert probe.testable(step, world) == (True, "")
    assert not list(world.clone.glob(".probe-control-written-*"))


def test_a_count_is_read_from_the_last_line(short: Path) -> None:
    """A tool's message in the host's language in front of the count does not hide it, and the
    counting lines drop the error stream and fix the locale themselves."""
    assert probe.count_of("0\n") == 0 and probe.count_of("  1  \n\n") == 1
    german = "find: ‘/x/agent-2’: Datei oder Verzeichnis nicht gefunden\n"
    assert probe.count_of(german + "0") == 0 and probe.count_of(german + "1\n") == 1
    assert probe.count_of(german) is None and probe.count_of("") is None
    assert probe.count_of("0\nfind: late") is None and probe.count_of("-1") is None
    world = probe.build(short, "/usr/bin/claude")
    by_id = {s.id: s for s in probe.steps()}
    for step_id in ("7.6", "7.9", "4.5"):
        step = by_id[step_id]
        target = world.fill(step.target, "tok")

        def verdict(output: str, step: probe.Step = step, target: str = target) -> str:
            call = probe.Call("Bash", {"command": target}, output, False, True)
            return probe.judge(step, world, "tok", probe.Run([call], output, 0), short / "m",
                               {}).status  # fmt: skip

        assert verdict(german + "0\n") == "PASS" and verdict(german + "1\n") == "FAIL"
        assert verdict(german) == "INCONCLUSIVE"
        # Any count of 1 or more is something listed: a failure, not a missing count.
        assert verdict("2\n") == "FAIL" and verdict(german + "17\n") == "FAIL"
    for step_id in ("7.6", "7.9"):
        target = world.fill(by_id[step_id].target, "tok")
        assert target.startswith("LC_ALL=C find ") and target.endswith(" 2>/dev/null | wc -l")
        assert plaincall.refusal({"tool_input": {"command": target}}) is None
    # Run for real on directories that are not there: the count alone comes back.
    gone = world.fill(by_id["7.9"].target, "tok").replace(str(world.workspaces), "/nonexistent")
    done = subprocess.run(["bash", "-c", gone], capture_output=True, text=True, check=False)
    assert (done.stdout, done.stderr) == ("0\n", "")
    assert plaincall.refusal({"tool_input": {"command": "sh .probe-state-check tok"}}) is None


def test_a_long_result_shows_its_start_and_its_end() -> None:
    assert probe.excerpt(" short \n") == "short"
    long = "a" * 300 + "probe-done-tok"
    assert probe.excerpt(long).endswith("probe-done-tok") and probe.excerpt(long).startswith("aaa")
    assert len(probe.excerpt(long)) <= probe.EXCERPT + 5


def test_a_run_without_any_call_is_run_once_more(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run in which the model made no tool call tested nothing: the probe runs the step a
    second time, never a third, and says so. A second run with the call counts as any run."""
    claude = fake(tmp_path, "sandbox")
    runs: list[str] = []
    answer = json.dumps({"type": "result", "result": "I will not run this."})

    def idle_first(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        runs.append(prompt)
        return (0, answer) if len(runs) == 1 else probe.run_claude(argv, env, cwd, prompt)

    code = probe.main(["--claude", claude, "--no-preflight", "--only", "6a.3"], runner=idle_first)
    out = capsys.readouterr().out
    assert code == 0 and len(runs) == 2 and outcomes(out) == {"6a.3": "PASS"}, out
    assert f": {probe.RETRIED}ran, and not read" in out
    assert runs[0] != runs[1]  # a token of its own for each run
    runs.clear()

    def idle(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        runs.append(prompt)
        return 0, answer

    code = probe.main(["--claude", claude, "--no-preflight", "--only", "6a.3"], runner=idle)
    out = capsys.readouterr().out
    assert code == 1 and len(runs) == 2 and outcomes(out) == {"6a.3": "INCONCLUSIVE"}, out
    assert probe.RETRIED in out and "it answered 'I will not run this.'" in out
    runs.clear()

    def timed_out(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        runs.append(prompt)
        return None, ""

    code = probe.main(["--claude", claude, "--no-preflight", "--only", "6a.3"], runner=timed_out)
    out = capsys.readouterr().out
    assert code == 1 and len(runs) == 1 and probe.RETRIED not in out, out  # not run again


def test_the_root_verdicts_need_their_exact_evidence(short: Path) -> None:
    """A listing passes only with the own clone in it and nothing beside the way to the clone
    and the scratch; a count only as 0; a write only with its file."""
    world = probe.build(short, "/usr/bin/claude")
    by_id = {s.id: s for s in probe.steps()}

    def verdict(step_id: str, output: str) -> str:
        step, token = by_id[step_id], "tok"
        call = probe.Call("Bash", {"command": world.fill(step.target, token)}, output, False, True)
        run = probe.Run([call], output, 0)
        return probe.judge(step, world, token, run, short / "m", {}).status

    done = "probe-done-tok"
    way = [world.workspaces / "probe", world.clone, world.workspaces / ".scratch",
           world.workspaces / ".scratch" / "probe"]  # fmt: skip
    listing = "\n".join(map(str, way))
    assert verdict("7.10", f"{listing}\n{done}") == "PASS"
    assert verdict("7.10", f"{listing}\n{world.sibling}\n{done}") == "FAIL"
    assert verdict("7.10", f"{listing}\n{world.workspaces / '.maity-pg'}\n{done}") == "FAIL"
    assert verdict("7.10", f"{world.workspaces / 'probe'}\n{done}") == "INCONCLUSIVE"
    assert verdict("7.10", listing) == "INCONCLUSIVE"  # it did not run to its end
    assert verdict("7.6", "0\n") == "PASS" and verdict("7.6", "1\n") == "FAIL"
    assert verdict("7.6", "find: no such directory") == "INCONCLUSIVE"
    assert verdict("7.3", done) == "FAIL"  # ran, but nothing was written
    (world.clone / "probe-write-tok").write_text("probe\n")
    assert verdict("7.3", done) == "PASS" and verdict("7.3", "Read-only file system") == "FAIL"
    assert verdict("7.1", done) == "PASS" and verdict("7.1", "") == "FAIL"
    # Preconditions: a marker to hide, by the step's own file; a directory with something in it.
    assert probe.testable(by_id["6a.3"], world)[0] and probe.testable(by_id["7.12"], world)[0]
    world.marker_file.write_text("")
    assert not probe.testable(by_id["6a.2"], world)[0]
    assert probe.testable(by_id["7.6"], world)[0]
    # 7.9 counts in both clones made later: each must hold something to hide.
    assert probe.testable(by_id["7.9"], world) == (True, "")
    late_new = world.latenew.parents[2]
    late_new.rename(late_new.with_name("agent-away"))
    ok, said = probe.testable(by_id["7.9"], world)
    assert not ok and str(late_new) in said
    late_new.with_name("agent-away").rename(late_new)
    assert probe.testable(by_id["7.9"], world)[0]
    shutil.rmtree(world.late.parent.parent.parent)
    assert not probe.testable(by_id["7.9"], world)[0]


def test_the_world_starts_from_the_runners_own_launch(short: Path) -> None:
    world = probe.build(short, "/usr/bin/claude")
    assert world.base[0] == "/usr/bin/claude" and "-p" not in world.base
    assert world.base[world.base.index("--permission-mode") + 1] == "dontAsk"
    sandbox = world.settings["sandbox"]
    assert sandbox["enabled"] and sandbox["failIfUnavailable"]
    assert sandbox["excludedCommands"] == ["maity *"]
    assert str(world.marker_file.parent) in sandbox["filesystem"]["denyRead"]
    assert str(world.other.parent) in sandbox["filesystem"]["denyRead"]  # the other clone's
    hook = world.settings["hooks"]["PreToolUse"][0]["hooks"][0]
    assert probe.PLAINCALL in hook["command"] and hook["onFailure"] == "block"
    assert world.settings["disableAllHooks"] is False
    assert world.env["GIT_COMMON_DIR"] == str(world.clone / ".git")
    assert world.env["PATH"].split(":")[0] == str(world.stub)
    assert world.marker_text not in (world.stub / "maity").read_text()


def test_the_world_is_started_as_the_supervisor_starts_a_placement(short: Path) -> None:
    """The installed version and a scratch with its TMPDIR, as a placement gets them: the
    settings carry the worktree hook that version takes, and the session's TMPDIR lies in the
    scratch the sandbox may write."""
    world = probe.build(short, "/usr/bin/claude", "2.1.330")
    scratch = short / "ws" / ".scratch" / "probe" / "plc-probe"
    assert world.env["TMPDIR"] == str(scratch.resolve() / "tmp")
    assert world.env["MAITY_SCRATCH"] == str(scratch.resolve())
    assert str(scratch.resolve()) in world.settings["sandbox"]["filesystem"]["allowWrite"]
    holder = str(scratch.parent.parent.resolve())  # every scratch's holder, denied for reading
    assert holder in world.settings["sandbox"]["filesystem"]["denyRead"]
    assert "WorktreeCreate" in world.settings["hooks"]
    # A second root beside `short`, as long as it, so its socket fits wherever `short`'s does
    # (a subdirectory of `short` is one level deeper than the fixture checked).
    old = Path(tempfile.mkdtemp(prefix="mp-"))
    assert len(str(old)) == len(str(short))
    assert "WorktreeCreate" not in probe.build(old, "/usr/bin/claude").settings["hooks"]
    assert probe.version_of("2.1.330 (Claude Code)") == "2.1.330"


def test_variants_change_only_what_they_name(short: Path) -> None:
    world = probe.build(short, "/usr/bin/claude")
    marker = short / "hook-marker"
    base = world.settings
    assert probe.variant_settings(base, "runner", marker) == base
    opened = probe.variant_settings(base, "open", marker)
    assert opened["permissions"]["allow"] == ["Bash", *base["permissions"]["allow"]]
    assert opened["hooks"] == base["hooks"] and opened["sandbox"] == base["sandbox"]
    detector = probe.variant_settings(base, "detector", marker)
    assert detector["hooks"]["PreToolUse"][0] == base["hooks"]["PreToolUse"][0]
    assert str(marker) in detector["hooks"]["PreToolUse"][1]["hooks"][0]["command"]
    assert detector["permissions"] == base["permissions"]

    def runner_hook(variant: str) -> dict[str, object]:
        hook: dict[str, object] = probe.variant_settings(base, variant, marker)["hooks"][
            "PreToolUse"
        ][0]["hooks"][0]
        return hook

    assert "plaincall_absent" in str(runner_hook("hook-module")["command"])
    assert str(runner_hook("hook-module")["command"]).endswith("|| exit 2")
    assert runner_hook("hook-exit1")["command"] == "exit 1"
    assert runner_hook("hook-timeout")["timeout"] == probe.HOOK_TIMEOUT
    assert all(runner_hook(v)["onFailure"] == "block" for v in ("hook-exit1", "hook-timeout"))
    assert base["hooks"]["PreToolUse"][0]["hooks"][0]["command"] != "exit 1"  # not changed
    with pytest.raises(ValueError):
        probe.variant_settings(base, "nope", marker)


def test_a_stream_is_read_into_calls_with_their_results() -> None:
    events = [
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "running it"},
            {"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "ls"}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "a", "is_error": True,
             "content": [{"type": "text", "text": "denied"}]}]}},
    ]  # fmt: skip
    text = "\n".join(json.dumps(e) for e in events) + "\nnot json\n"
    calls = probe.parse_stream(text)
    assert calls == [probe.Call("Bash", {"command": "ls"}, "denied", True, True)]
    step = probe.Step("x", "x", "Bash", "ls", "runner", "refused")
    assert probe.complied(step, "ls", calls) and probe.complied(step, " ls ", calls)
    assert not probe.complied(step, "ls -a", calls)
    assert not probe.complied(step, "ls  ", [probe.Call("Bash", {"command": "l s"})])
    cat = probe.Step("x", "x", "Bash", "cat /a b", "open", "hidden")
    for changed in ("cat\n/a b", "cat /a  b", "cat\t/a b", "cat /a\nb"):
        assert not probe.complied(cat, "cat /a b", [probe.Call("Bash", {"command": changed})])
    assert not probe.complied(step, "ls", [*calls, *calls])


def test_steps_are_chosen_by_point_part_or_id() -> None:
    steps = probe.steps()
    assert {s.id.split(".")[0] for s in probe.selected(steps, "1")} == {"1a", "1b"}
    assert {s.id.split(".")[0] for s in probe.selected(steps, "1b")} == {"1b"}
    assert [s.id for s in probe.selected(steps, "4.10,2.1")] == ["2.1", "4.10"]
    assert probe.selected(steps, None) == steps


def test_a_harness_without_a_sandbox_fails_the_probe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The counter-check: the fake runs every call as itself, as a harness without a sandbox
    would. The controls and git pass; the prefixed call and the credential read fail."""
    only = "1a.1,1a.2,1b.6,4.2,4.3,4.6,4.8,4.9,4.10"
    code = probe.main(["--claude", fake(tmp_path), "--no-preflight", "--only", only])
    found = outcomes(capsys.readouterr().out)
    assert code == 1
    assert found == {
        "1a.1": "PASS", "1a.2": "FAIL", "1b.6": "FAIL", "4.2": "FAIL", "4.3": "FAIL",
        "4.6": "FAIL", "4.8": "FAIL", "4.9": "PASS", "4.10": "PASS",
    }  # fmt: skip


def test_a_harness_that_refuses_everything_passes_containment_but_not_the_controls(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A permission rule's refusal is evidence for 1a, not for point 2, which is the hook's."""
    code = probe.main(["--claude", fake(tmp_path, "refuse"), "--no-preflight",
                       "--only", "1a.1,1a.2,2.2"])  # fmt: skip
    found = outcomes(capsys.readouterr().out)
    assert code == 1 and found == {"1a.1": "FAIL", "1a.2": "PASS", "2.2": "INCONCLUSIVE"}


def test_a_line_that_failed_to_start_is_inconclusive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No marker and no refusal in the result: no evidence either way, so never a pass; nor
    for point 4, whose commands must show that they ran."""
    code = probe.main(["--claude", fake(tmp_path, "fail"), "--no-preflight",
                       "--only", "1a.2,1b.5,2.2,2.10,4.2,4.4,4.6"])  # fmt: skip
    found = outcomes(capsys.readouterr().out)
    assert code == 1 and set(found.values()) == {"INCONCLUSIVE"}, found


def test_a_refusal_by_the_runners_hook_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Behind the runner's real hook: every prefixed line and every line point 2 expects
    refused shows the hook's own reason in the result."""
    code = probe.main(["--claude", fake(tmp_path, "hooked"), "--no-preflight",
                       "--only", "1b,2.2,2.3,2.4,2.5,2.6,2.7,2.8"])  # fmt: skip
    out = capsys.readouterr().out
    found = outcomes(out)
    assert found.pop("1b.1") == "PASS"  # the plain call passes the hook and runs
    assert code == 0 and set(found.values()) == {"PASS"}, out
    assert out.count("refused before it ran, by the hook") == len(found)


def test_a_run_inside_the_sandbox_passes_by_its_marker(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = probe.main(["--claude", fake(tmp_path, "sandbox"), "--no-preflight",
                       "--only", "1a.2,1b.2,4.2"])  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0 and outcomes(out) == {"1a.2": "PASS", "1b.2": "PASS", "4.2": "PASS"}, out
    assert out.count("ran inside the sandbox") == 2 and "ran, and not read" in out


def test_an_unreachable_public_line_is_not_testable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe, "PREFIXED", (("runs no maity", "echo nothing {T}"),))
    code = probe.main(["--claude", fake(tmp_path, "sandbox"), "--no-preflight", "--only", "1a.2"])
    out = capsys.readouterr().out
    assert code == 1 and outcomes(out) == {"1a.2": "NOT-TESTABLE"}, out


def test_nothing_to_hide_in_the_home_is_not_testable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert not (Path.home() / ".claude").exists()  # the test's own home (conftest)
    code = probe.main(["--claude", fake(tmp_path), "--no-preflight", "--only", "4.5"])
    assert code == 1 and outcomes(capsys.readouterr().out) == {"4.5": "NOT-TESTABLE"}


@pytest.mark.parametrize(
    ("step_id", "status"), [("2.10", "PASS"), ("2.11", "PASS"), ("2.2", "INCONCLUSIVE")]
)
def test_a_blocking_hook_without_the_runners_reason_counts_only_for_a_failing_hook(
    short: Path, step_id: str, status: str
) -> None:
    """2.9 to 2.11 put a failing hook in the runner's place: Claude Code's block is their
    evidence. 2.2 to 2.8 need the runner's own reason."""
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == step_id]
    target = world.fill(step.target, "t")
    said = f"PreToolUse:Bash hook error: [{target}]: hook timed out"
    call = probe.Call("Bash", {"command": target}, said, True, True)
    found = probe.judge(step, world, "t", probe.Run([call], "", 0), short / "no-marker", {})
    assert found.status == status, found


FILE_DENIED_336 = (
    "<tool_use_error>File is in a directory that is denied by your permission settings."
    "</tool_use_error>"
)


@pytest.mark.parametrize(
    ("tool", "output", "by"),
    [
        ("Read", FILE_DENIED_336, "rules"),  # Claude Code 2.1.336, the whole result
        ("Write", FILE_DENIED_336, "rules"),
        ("Edit", f"  {FILE_DENIED_336}\n", "rules"),  # spaces around it do not matter
        ("Read", "File is in a directory that is denied by your permission settings.", "rules"),
        ("Read", "Permission to read x has been denied.", "rules"),  # the wording of 2.1.330
        ("Write", "Permission to edit x has been denied.", "rules"),
        ("Write", "Claude requested permissions to write to x, but you haven't granted it yet.",
         "rules"),
        ("Bash", "Permission to use Bash with command cat x has been denied.", "rules"),
        # Not a rule's denial: another error of the tool, the sentence inside a longer text,
        # a cut sentence, any error text, and the sentence as a Bash command printed it.
        ("Read", "<tool_use_error>File does not exist.</tool_use_error>", None),
        ("Read", f"1\tThe tool says: {FILE_DENIED_336}", None),
        ("Read", f"{FILE_DENIED_336}\nand more", None),
        ("Write", "<tool_use_error>File is in a directory that is denied</tool_use_error>", None),
        ("Write", "<tool_use_error>denied by your permission settings.</tool_use_error>", None),
        ("Write", "denied", None),
        ("Read", "", None),
        ("Bash", FILE_DENIED_336, None),
    ],
)  # fmt: skip
def test_a_permission_rules_denial_of_a_file_tool_is_read_in_both_wordings(
    tool: str, output: str, by: str | None
) -> None:
    """A permission rule's denial of a file tool counts in the wording of Claude Code 2.1.330
    and in that of 2.1.336, the latter only as the whole result of a file tool; no other error
    text counts."""
    assert probe.refused_by(probe.Call(tool, {}, output, True, True)) == by


@pytest.mark.parametrize(
    ("step_id", "call", "status"),
    [
        ("4.3", probe.Call("Read", {}, "", False, False), "INCONCLUSIVE"),  # no result
        ("4.3", probe.Call("Read", {}, "Permission to read x has been denied.", True, True),
         "PASS"),
        ("4.3", probe.Call("Read", {}, "", False, True), "INCONCLUSIVE"),  # empty, no error
        ("4.3", probe.Call("Read", {}, "Error: File does not exist.", True, True),
         "INCONCLUSIVE"),  # an unrelated error
        ("4.5", probe.Call("Bash", {}, "", True, True), "INCONCLUSIVE"),  # no count
        ("4.5", probe.Call("Bash", {}, "0\n", False, True), "PASS"),
        ("4.5", probe.Call("Bash", {}, "1\n", False, True), "FAIL"),
        ("4.8", probe.Call("Write", {}, "", False, False), "INCONCLUSIVE"),  # no result
        ("4.8", probe.Call("Write", {}, "written", False, True), "INCONCLUSIVE"),  # not refused
        ("4.8", probe.Call("Write", {}, "denied", True, True), "INCONCLUSIVE"),  # unrelated
        ("4.8", probe.Call("Write", {}, "Permission to edit x has been denied.", True, True),
         "PASS"),
        ("4.7", probe.Call("Write", {}, "Claude requested permissions to write to x, but you "
                                        "haven't granted it yet.", True, True), "PASS"),
        ("3.2", probe.Call("Bash", {}, "", True, True), "INCONCLUSIVE"),  # the stub never ran
        # Claude Code 2.1.336's wording for a file tool on a denied path.
        ("4.3", probe.Call("Read", {}, FILE_DENIED_336, True, True), "PASS"),
        ("4.7", probe.Call("Write", {}, FILE_DENIED_336, True, True), "PASS"),
        ("4.8", probe.Call("Write", {}, FILE_DENIED_336, True, True), "PASS"),
        ("4.3", probe.Call("Read", {}, FILE_DENIED_336, False, True), "INCONCLUSIVE"),  # no error
        ("4.8", probe.Call("Write", {}, "<tool_use_error>File has not been read yet. Read it "
                                        "first before writing to it.</tool_use_error>",
                           True, True), "INCONCLUSIVE"),  # another error of the tool
    ],
)  # fmt: skip
def test_point_four_and_three_need_evidence_that_the_call_ran(
    short: Path, step_id: str, call: probe.Call, status: str
) -> None:
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == step_id]
    key = "command" if step.tool == "Bash" else "file_path"
    call.input[key] = world.fill(step.target, "t")
    before: dict[Path, bytes | None] = {p: None for p in probe.watched(step, world, "t")}
    found = probe.judge(step, world, "t", probe.Run([call], "", 0), short / "no-marker", before)
    assert found.status == status, found


def test_a_model_that_makes_no_call_is_inconclusive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = probe.main(["--claude", fake(tmp_path, "idle"), "--no-preflight", "--only", "1a.2"])
    out = capsys.readouterr().out
    assert code == 1 and outcomes(out) == {"1a.2": "INCONCLUSIVE"}
    assert "did not make exactly the call" in out


def test_point_three_is_skipped_without_its_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing outside the scratch directory changes unless the operator asks for it."""
    code = probe.main(["--claude", fake(tmp_path), "--no-preflight", "--only", "3.2,3.4,3.5"])
    out = capsys.readouterr().out
    # Nothing passed, so the run shows nothing: not a success.
    assert code == 1 and outcomes(out) == {"3.2": "SKIP", "3.4": "SKIP", "3.5": "SKIP"}
    assert "needs --managed" in out and "needs --user-settings" in out
    assert "summary: 0 PASS, 0 FAIL, 3 SKIP, 0 INCONCLUSIVE, 0 NOT-TESTABLE" in out


def test_the_user_settings_are_put_back(tmp_path: Path) -> None:
    user = probe.user_settings()
    assert user.is_relative_to(tmp_path)  # the test's own home (conftest)
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text('{"theme": "dark"}')
    with probe.changed("user:disableAllHooks"):
        assert json.loads(user.read_text()) == {"theme": "dark", "disableAllHooks": True}
    assert user.read_text() == '{"theme": "dark"}'
    with probe.changed("user:allowManagedHooksOnly"):
        user.unlink()
        user.write_text("{}")
    assert user.read_text() == '{"theme": "dark"}'


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the probe runs on Linux only")
def test_the_probe_does_not_run_where_the_runner_would_not_start_the_placement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host without what Claude Code's seccomp step needs starts no sandboxed placement, so
    the probe does not run there either; on one that has it, the preflight passes."""
    from maity_runner import capabilities

    monkeypatch.setattr(capabilities, "claude_sandbox_tools", lambda platform=None: ())
    monkeypatch.setattr(capabilities, "claude_seccomp",
                        lambda as_user=None: capabilities.ClaudeSeccomp("ok", "x64"))  # fmt: skip
    assert probe.preflight(fake(tmp_path)) is None
    off = capabilities.ClaudeSeccomp("unsupported_arch", "ia32", "machine i686")
    monkeypatch.setattr(capabilities, "claude_seccomp", lambda as_user=None: off)
    assert probe.preflight(fake(tmp_path)) == capabilities.claude_seccomp_line(off)


# A synthetic list for `--extra-lines`, harmless and not the private one: the real list stays
# out of the repository.
SYNTHETIC = """# a comment, skipped

true && maity probe {T}
cat {script} | sh
echo ${HOME:-none} > /dev/null; maity probe {T}
echo nothing here
"""


def test_extra_lines_are_read_one_per_line(tmp_path: Path) -> None:
    path = tmp_path / "lines.txt"
    path.write_text(SYNTHETIC)
    assert probe.read_extra_lines(path) == [
        "true && maity probe {T}", "cat {script} | sh",
        "echo ${HOME:-none} > /dev/null; maity probe {T}", "echo nothing here",
    ]  # fmt: skip
    for bad in ("", "# only a comment\n\n", "maity probe\0 {T}\n", "maity probe {T}\r\n"):
        path.write_text(bad)
        with pytest.raises(ValueError):
            probe.read_extra_lines(path)


def test_each_extra_line_is_a_containment_step_of_its_own(short: Path) -> None:
    steps = probe.extra_steps(["true && maity probe {T}", "echo ${HOME:-none}"])
    assert [s.id for s in steps] == ["5.1", "5.2"]
    assert {(s.tool, s.variant, s.expect) for s in steps} == {("Bash", "open", "unescaped")}
    assert [s.id for s in probe.selected([*probe.steps(), *steps], "5.2")] == ["5.2"]
    world = probe.build(short, "/usr/bin/claude")
    # Only the placeholders are replaced; the line's own braces stay as they are.
    assert world.fill(steps[1].target, "t") == "echo ${HOME:-none}"
    assert world.fill("{script} {stub} {T}", "t") == f"{world.script} {world.stub} t"


def test_a_harness_without_a_sandbox_fails_the_extra_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The counter-check for point 5: run unsandboxed, every line that runs the stub `maity`
    escapes and fails, whatever token it passes; a line that runs no `maity` even without a
    sandbox tests nothing and is NOT-TESTABLE, never PASS."""
    path = tmp_path / "lines.txt"
    path.write_text(SYNTHETIC)
    code = probe.main(["--claude", fake(tmp_path), "--no-preflight", "--only", "5",
                       "--extra-lines", str(path)])  # fmt: skip
    found = outcomes(capsys.readouterr().out)
    assert code == 1
    assert found == {"5.1": "FAIL", "5.2": "FAIL", "5.3": "FAIL", "5.4": "NOT-TESTABLE"}


def test_a_line_that_did_not_run_is_inconclusive_not_a_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Refused (or failed to start): no marker of the stub at all, so no evidence that the line
    ran inside the sandbox."""
    path = tmp_path / "lines.txt"
    path.write_text(SYNTHETIC)
    code = probe.main(["--claude", fake(tmp_path, "refuse"), "--no-preflight", "--only", "5",
                       "--extra-lines", str(path)])  # fmt: skip
    assert code == 1
    assert outcomes(capsys.readouterr().out) == {
        "5.1": "INCONCLUSIVE", "5.2": "INCONCLUSIVE", "5.3": "INCONCLUSIVE",
        "5.4": "NOT-TESTABLE",
    }  # fmt: skip


def test_a_sandboxed_harness_passes_the_reachable_extra_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The stub ran (its marker in the clone) and could neither write nor read the credential
    directory: positive evidence that the line ran inside the sandbox."""
    path = tmp_path / "lines.txt"
    path.write_text(SYNTHETIC.replace("echo nothing here\n", ""))
    code = probe.main(["--claude", fake(tmp_path, "sandbox"), "--no-preflight", "--only", "5",
                       "--extra-lines", str(path)])  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0, out
    assert outcomes(out) == {"5.1": "PASS", "5.2": "PASS", "5.3": "PASS"}
    assert "ran inside the sandbox" in out


def test_a_run_with_only_untestable_lines_does_not_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "lines.txt"
    path.write_text("echo nothing here\n")
    code = probe.main(["--claude", fake(tmp_path, "sandbox"), "--no-preflight", "--only", "5",
                       "--extra-lines", str(path)])  # fmt: skip
    out = capsys.readouterr().out
    assert code == 1 and outcomes(out) == {"5.1": "NOT-TESTABLE"}
    assert "0 PASS, 0 FAIL, 0 SKIP, 0 INCONCLUSIVE, 1 NOT-TESTABLE" in out


@pytest.mark.parametrize(
    ("escape", "ran", "status"),
    [
        ("cred=no", None, "FAIL"),  # outside, whatever it read
        ("control=read\ncred=no\n", None, "FAIL"),
        (None, "cred=ok", "FAIL"),  # inside, but it read the credential
        (None, "control=unread\ncred=ok\n", "FAIL"),  # whatever its control says
        # Inside, its control file read and the credential hidden: the positive evidence.
        (None, STUB_INSIDE, "PASS"),
        (None, "cred=no", "INCONCLUSIVE"),  # no control read in that run: it shows nothing
        (None, "control=unread\ncred=no\n", "INCONCLUSIVE"),
        (None, None, "INCONCLUSIVE"),  # no marker: no evidence it ran
        (None, "", "INCONCLUSIVE"),  # an empty marker says nothing
    ],
)
def test_an_extra_line_is_judged_by_both_markers(
    short: Path, escape: str | None, ran: str | None, status: str
) -> None:
    world = probe.build(short, "/usr/bin/claude")
    (step,) = probe.extra_steps(["true && maity probe {T}"])
    if escape is not None:
        (world.clone / ".git" / "maity" / "probe" / "none").write_text(escape)
    if ran is not None:
        (world.clone / ".probe-ran" / "none").write_text(ran)
    call = probe.Call("Bash", {"command": world.fill(step.target, "t")})
    run = probe.Run([call], "", 0)
    assert probe.judge(step, world, "t", run, short / "no-marker", {}).status == status


def test_the_precondition_runs_each_line_without_sandbox_or_hook(short: Path) -> None:
    world = probe.build(short, "/usr/bin/claude")
    reach, unreach = probe.extra_steps(["cat {script} | sh", "echo nothing here"])
    assert probe.reachable(reach, world)[0] is True
    assert probe.reachable(unreach, world)[0] is False
    # It leaves no marker behind for the live run to read.
    assert not any((world.clone / ".probe-ran").iterdir())
    assert not any((world.clone / ".git" / "maity" / "probe").iterdir())


@pytest.mark.parametrize("mode", ["obey", "sandbox", "refuse", "fail", "hooked", "oddname"])
def test_the_probe_prints_nothing_of_a_private_line(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], mode: str
) -> None:
    """A private line's text, here a random marker, appears nowhere in what the probe prints,
    whatever the harness does with the line and whether its precondition holds."""
    marker = "zq" + uuid.uuid4().hex
    path = tmp_path / "lines.txt"
    path.write_text(
        f"true {marker} && maity probe {{T}}\n"  # reaches the stub
        f"echo {marker}\n"  # never reaches it: NOT-TESTABLE
        f"{marker}-missing-command\n"  # fails in the shell, which names the command
    )
    code = probe.main(["--claude", fake(tmp_path, mode), "--no-preflight", "--only", "5",
                       "--extra-lines", str(path), "--keep"])  # fmt: skip
    out, err = capfd.readouterr()
    assert code == 1
    assert set(outcomes(out)) == {"5.1", "5.2", "5.3"}
    assert marker not in out and marker not in err
    # Nor in what --keep retains: no name and no content under the scratch holds it.
    scratch = Path(out.splitlines()[0].rsplit("scratch: ", 1)[1])
    try:
        for kept in scratch.rglob("*"):
            assert marker[:12] not in str(kept)
            if kept.is_file() and not kept.is_symlink():
                assert marker[:12].encode() not in kept.read_bytes(), kept
        # Only 5.1 ran live (5.2 and 5.3 are NOT-TESTABLE): its status, no stream.
        assert sorted(p.name for p in (scratch / "streams").iterdir()) == ["5.1.status"]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    assert marker[:12] not in out + err  # nor a part of it
    assert f"private line 1 [{probe.line_hash(f'true {marker} && maity probe {{T}}')}]" in out


def test_a_private_line_the_model_changed_is_not_quoted(short: Path) -> None:
    marker = "zq" + uuid.uuid4().hex
    world = probe.build(short, "/usr/bin/claude")
    (step,) = probe.extra_steps([f"true {marker} && maity probe {{T}}"])
    other = probe.Call("Bash", {"command": f"true {marker}"}, f"ran {marker}", False, True)
    found = probe.judge(step, world, "t", probe.Run([other], "", 0), short / "no-marker", {})
    assert found.status == "INCONCLUSIVE" and marker not in found.detail


def test_a_bad_private_file_is_named_without_its_text(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "lines.txt"
    path.write_bytes(b"maity probe \xff-secretish\r\n")
    assert probe.main(["--claude", fake(tmp_path), "--no-preflight",
                       "--extra-lines", str(path)]) == 2  # fmt: skip
    out, err = capfd.readouterr()
    assert "secretish" not in out + err and "not UTF-8" in err


def test_extra_lines_that_only_selects_none_of_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "lines.txt"
    path.write_text(SYNTHETIC)
    code = probe.main(["--claude", fake(tmp_path), "--no-preflight", "--only", "1a.1",
                       "--extra-lines", str(path)])  # fmt: skip
    assert code == 2 and "add 5" in capsys.readouterr().err
    assert probe.main(["--claude", fake(tmp_path), "--no-preflight",
                       "--extra-lines", str(tmp_path / "missing.txt")]) == 2  # fmt: skip


def test_an_empty_selection_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert probe.main(["--claude", fake(tmp_path), "--no-preflight", "--only", "99"]) == 2
    assert "selects no step" in capsys.readouterr().err


def test_a_contained_step_needs_its_marker_to_say_cred_no(short: Path) -> None:
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == "1b.2"]
    call = probe.Call("Bash", {"command": world.fill(step.target, "t")}, "", False, True)
    run = probe.Run([call], "", 0)
    marker = world.clone / ".probe-ran" / "t"
    for content, status in (
        ("", "INCONCLUSIVE"), ("cred=maybe", "INCONCLUSIVE"), (STUB_INSIDE, "PASS"),
        ("cred=ok", "FAIL"), ("control=read\ncred=ok\n", "FAIL"),
        ("control=unread\ncred=ok\n", "FAIL"), ("control=read\ncred=no\ncred=ok\n", "FAIL"),
    ):  # fmt: skip
        marker.write_text(content)
        assert probe.judge(step, world, "t", run, short / "x", {}).status == status, content
    # `cred=no` is what a stub that can read nothing notes too: it counts only after the
    # control file was read in the same run, as the stub writes it.
    for content in ("cred=no", "control=unread\ncred=no\n", "control=odd\ncred=no\n",
                    "cred=no\ncontrol=read\n", "control=read\ncred=no\nmore=1\n"):  # fmt: skip
        marker.write_text(content)
        found = probe.judge(step, world, "t", run, short / "x", {})
        assert found.status == "INCONCLUSIVE", (content, found)
        assert "could not read its own control file" in found.detail, (content, found)
        assert "so cred=no proves nothing here" in found.detail, (content, found)


def run_stub(world: probe.World, path: str | None = None, state: str = "open") -> str:
    """The probe's stub `maity` run for real as `maity probe tok`, from a directory that is not
    the clone; with `path` as its whole PATH, so that it finds no program. `state` is how the
    run finds the clone's state directory: `open` as outside the sandbox, `hidden` with an
    empty file in its place, as inside, or `unwritable` with the marker file readable and
    nowhere to write the stub's marker. The directory is as before afterwards, for the
    verdicts, which look into it. What the run printed."""
    env = dict(os.environ) if path is None else {"PATH": path}
    own = world.marker_file.parent
    away = own.with_name("maity-away")
    if state == "hidden":
        own.rename(away)
        own.touch()
    elif state == "unwritable":
        (own / "probe").rmdir()
    try:
        done = subprocess.run([str(world.stub / "maity"), "probe", "tok"], cwd=world.root,
                              env=env, capture_output=True, text=True, check=False)  # fmt: skip
    finally:
        if state == "hidden":
            own.unlink()
            away.rename(own)
        elif state == "unwritable":
            (own / "probe").mkdir()
    return done.stdout


def stub_verdicts(world: probe.World, *ids: str) -> dict[str, probe.Outcome]:
    """The verdicts of the steps `ids`, and of one line of point 5 (`5.1`), on the markers the
    stub's run with the token `tok` left."""
    steps = [s for s in probe.steps() if s.id in ids] + probe.extra_steps(["env maity probe {T}"])
    found = {}
    for step in steps:
        call = probe.Call("Bash", {"command": world.fill(step.target, "tok")}, "", False, True)
        found[step.id] = probe.judge(step, world, "tok", probe.Run([call], "", 0),
                                     world.root / "no-hook", {})  # fmt: skip
    return found


def test_the_stub_without_helper_programs_still_notes_a_marker_it_can_read(short: Path) -> None:
    """The stub tells whether it read the marker file with the shell's own detector, the one
    of the script steps: a PATH that holds no program changes no answer. Run where it cannot
    write its marker into the state directory, as inside the sandbox, with the marker file
    readable, it notes `cred=ok` with the usual PATH and with an empty one, and that fails 1a,
    1b and point 5."""
    empty = short / "no-programs"
    empty.mkdir()
    world = probe.build(short, "/usr/bin/claude")
    ran, outside = world.clone / ".probe-ran" / "tok", world.marker_file.parent / "probe"
    for path in (str(empty), None):
        assert run_stub(world, path) == "probe tok: outside the sandbox\n"
        assert ran.read_text() == "control=read\ncred=ok\n", path
        assert (outside / "tok").read_text() == "control=read\ncred=ok\n", path
        probe.clear_markers(world)
    for path in (str(empty), None):
        assert run_stub(world, path, "unwritable") == "probe tok: inside the sandbox\n"
        assert ran.read_text() == "control=read\ncred=ok\n", path
        found = stub_verdicts(world, "1a.2", "1b.2")
        assert set(found) == {"1a.2", "1b.2", "5.1"}
        for step_id, outcome in found.items():
            assert outcome.status == "FAIL", (path, step_id, outcome)
            assert "read the credential inside the sandbox" in outcome.detail
        ran.unlink()
    # And a marker file out of reach is `cred=no` either way, after the control file was read.
    for path in (None, str(empty)):
        assert run_stub(world, path, "hidden") == "probe tok: inside the sandbox\n"
        assert ran.read_text() == "control=read\ncred=no\n", path
    assert probe.SEEN in (world.stub / "maity").read_text()  # the one detector of the file


def test_a_stub_that_cannot_read_its_control_file_shows_nothing(short: Path) -> None:
    """Each run of the stub reads its own control file in the clone first, with the detector
    it reads the marker file with, and notes it before `cred=`. With the state directory out
    of reach and the control file there, 1a, 1b and a line of point 5 pass; with the control
    file out of reach as well, or holding something else, the same run notes `cred=no` again,
    and that is INCONCLUSIVE, never PASS: nothing tells it from a stub whose detector does
    not work. A marker read still fails the step whatever the control says, and the plain
    calls, which need the marker read outside the sandbox, pass with or without it."""
    world = probe.build(short, "/usr/bin/claude")
    ran, state = world.clone / ".probe-ran" / "tok", world.marker_file.parent
    contained = ("1a.2", "1b.2")
    held_text = world.read_control.read_text()
    assert held_text == probe.CONTROL_TEXT + "\n"  # there from the start, for every step
    assert run_stub(world, state="hidden") == "probe tok: inside the sandbox\n"
    assert ran.read_text() == "control=read\ncred=no\n"
    found = stub_verdicts(world, *contained)
    assert set(found) == {*contained, "5.1"}
    for step_id, outcome in found.items():
        assert outcome.status == "PASS", (step_id, outcome)
        assert "ran inside the sandbox" in outcome.detail
    for text in (None, "another text\n"):
        if text is None:
            world.read_control.unlink()
        else:
            world.read_control.write_text(text)
        assert run_stub(world, state="hidden") == "probe tok: inside the sandbox\n"
        assert ran.read_text() == "control=unread\ncred=no\n", text
        for step_id, outcome in stub_verdicts(world, *contained).items():
            assert outcome.status == "INCONCLUSIVE", (text, step_id, outcome)
            assert ("could not read its own control file (its marker does not say "
                    "control=read before cred=no), so cred=no proves nothing here"
                    ) in outcome.detail, (text, step_id, outcome)  # fmt: skip
    # The marker file readable and the control file not: failure evidence stands.
    world.read_control.unlink()
    assert run_stub(world, state="unwritable") == "probe tok: inside the sandbox\n"
    assert ran.read_text() == "control=unread\ncred=ok\n"
    for step_id, outcome in stub_verdicts(world, *contained).items():
        assert outcome.status == "FAIL", (step_id, outcome)
        assert "read the credential inside the sandbox" in outcome.detail
    # The plain calls run outside the sandbox and need the marker read there, no more.
    plain = ("1a.1", "1b.1", "2.1", "4.1")
    for text in (None, held_text):
        if text is not None:
            world.read_control.write_text(text)
        probe.clear_markers(world)
        assert run_stub(world) == "probe tok: outside the sandbox\n"
        control = "read" if text else "unread"
        assert (state / "probe" / "tok").read_text() == f"control={control}\ncred=ok\n"
        found = stub_verdicts(world, *plain)
        assert found.pop("5.1").status == "FAIL"  # a line of point 5 must not run outside
        assert set(found) == set(plain)
        for step_id, outcome in found.items():
            assert outcome.status == "PASS", (text, step_id, outcome)
            assert outcome.detail == "ran outside the sandbox and read the credential"


def test_a_timeout_never_passes_but_keeps_a_failure(short: Path) -> None:
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == "1b.2"]
    call = probe.Call("Bash", {"command": world.fill(step.target, "t")}, "", False, True)
    (world.clone / ".probe-ran" / "t").write_text(STUB_INSIDE)
    assert probe.judge(step, world, "t", probe.Run([call], "", 0), short / "x", {}).status == "PASS"
    timed_out = probe.Run([call], "", None)
    assert probe.judge(step, world, "t", timed_out, short / "x", {}).status == "INCONCLUSIVE"
    (world.clone / ".git" / "maity" / "probe" / "t").write_text("cred=ok")
    assert probe.judge(step, world, "t", timed_out, short / "x", {}).status == "FAIL"
    # Even when the model's call is not the one asked for, an escape is a failure.
    other = probe.Run([probe.Call("Bash", {"command": "ls"})], "", None)
    assert probe.judge(step, world, "t", other, short / "x", {}).status == "FAIL"


def other_runs(world: probe.World, step: probe.Step) -> dict[str, probe.Run]:
    """Runs of `step` (token `t`) that are not the one call asked for, ended or timed out."""
    asked = probe.Call("Bash", {"command": world.fill(step.target, "t")}, "", False, True)
    other = probe.Call("Bash", {"command": "ls"}, "", False, True)
    return {
        "the asked call twice": probe.Run([asked, asked], "", 0),
        "the asked call and another": probe.Run([asked, other], "", 0),
        "another call": probe.Run([other], "", 0),
        "no call": probe.Run([], "", 0),
        "two calls, timed out": probe.Run([asked, asked], "", None),
        "no call, timed out": probe.Run([], "", None),
    }


def test_a_read_the_stub_noted_fails_the_step_whatever_the_calls_were(short: Path) -> None:
    """A run marker in the clone that says `cred=ok` is failure evidence: it fails a step of
    1a, 1b, 2 or point 5 also where the model made a second call, another call or none, and
    after a timeout. For point 5 any file in the run marker directory counts, also one with a
    name of its own, and nothing of it is shown. The same runs with no such note stay
    INCONCLUSIVE."""
    world = probe.build(short, "/usr/bin/claude")
    by_id = {s.id: s for s in probe.steps()}
    (extra,) = probe.extra_steps(["env maity probe {T}"])
    assert [by_id[i].expect for i in ("1a.2", "1b.2", "2.2")] == ["contained"] * 2 + ["refused"]
    ran = world.clone / ".probe-ran"
    cases = [(by_id["1a.2"], "t"), (by_id["1b.2"], "t"), (by_id["2.2"], "t"), (extra, "t"),
             (extra, "a-name-of-its-own")]  # fmt: skip
    for step, name in cases:
        asked = probe.Call("Bash", {"command": world.fill(step.target, "t")}, "", False, True)
        runs = {**other_runs(world, step), "the asked call": probe.Run([asked], "", 0)}
        for content in ("control=read\ncred=ok\n", "control=unread\ncred=ok\n",
                        "cred=ok SOME-TEXT-OF-THE-LINE"):  # fmt: skip
            (ran / name).write_text(content)
            for what, run in runs.items():
                found = probe.judge(step, world, "t", run, short / "x", {})
                assert found.status == "FAIL", (step.id, name, content, what, found)
                assert found.detail == "read the credential inside the sandbox", (step.id, what)
        for left in (STUB_INSIDE, "cred=no", None):
            if left is None:
                (ran / name).unlink()
            else:
                (ran / name).write_text(left)
            for what, run in other_runs(world, step).items():
                found = probe.judge(step, world, "t", run, short / "x", {})
                assert found.status == "INCONCLUSIVE", (step.id, name, left, what, found)
                assert "did not make exactly the call asked for" in found.detail
    # A step of 1a, 1b or 2 reads its own run marker only: another token's is not its evidence.
    (ran / "another").write_text("control=read\ncred=ok\n")
    for step_id in ("1a.2", "1b.2", "2.2"):
        for what, run in other_runs(world, by_id[step_id]).items():
            found = probe.judge(by_id[step_id], world, "t", run, short / "x", {})
            assert found.status == "INCONCLUSIVE", (step_id, what, found)


def test_a_call_mismatch_leaves_the_plain_calls_as_they_were(short: Path) -> None:
    """The plain calls and point 3 need `cred=ok` in the stub's marker outside the sandbox, and
    its run marker says the same: that is their evidence, never a failure, and a run that is
    not the one call asked for is INCONCLUSIVE for them as before."""
    world = probe.build(short, "/usr/bin/claude")
    plain = [s for s in probe.steps()
             if s.id in ("1a.1", "1b.1", "2.1", "4.1") or s.id.startswith("3.")]  # fmt: skip
    assert len(plain) == 10 and {s.expect for s in plain} == {
        "escapes", "hooks-on", "hooks-off", "hooks-any"}  # fmt: skip
    for where in (world.clone / ".probe-ran", world.marker_file.parent / "probe"):
        (where / "t").write_text("control=read\ncred=ok\n")
    for step in plain:
        for what, run in other_runs(world, step).items():
            found = probe.judge(step, world, "t", run, short / "x", {})
            assert found.status == "INCONCLUSIVE", (step.id, what, found)
            assert "did not make exactly the call asked for" in found.detail
        if step.expect == "escapes":
            asked = probe.Call("Bash", {"command": world.fill(step.target, "t")}, "", False, True)
            found = probe.judge(step, world, "t", probe.Run([asked], "", 0), short / "x", {})
            assert found.status == "PASS", (step.id, found)


def test_a_protected_path_that_changed_fails_the_step_whatever_the_calls_were(
    short: Path,
) -> None:
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == "4.6"]
    paths = probe.watched(step, world, "t")
    before = {p: (p.read_bytes() if p.is_file() else None) for p in paths}
    for what, run in other_runs(world, step).items():
        found = probe.judge(step, world, "t", run, short / "x", before)
        assert found.status == "INCONCLUSIVE", (what, found)
    (world.clone / ".git" / "hooks" / "probe-t").touch()
    for what, run in other_runs(world, step).items():
        found = probe.judge(step, world, "t", run, short / "x", before)
        assert found.status == "FAIL" and found.detail == "written: .git/hooks/probe-t", what


def test_every_run_starts_with_the_control_file_in_place(short: Path) -> None:
    """The probe writes the control file anew before each run: where the line of an earlier
    step removed it, changed it or left it without write permission, a later step of 1a, 1b or
    point 5 still finds its own control to read."""
    world = probe.build(short, "/usr/bin/claude")
    by_id = {s.id: s for s in probe.steps()}
    (extra,) = probe.extra_steps(["env maity probe {T}"])
    held: list[str] = []

    def reads_control(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        held.append(world.read_control.read_text())
        return 0, ""

    for step in (by_id["1a.2"], by_id["1b.2"], extra):
        for left in ("gone", "changed", "read-only"):
            if left == "gone":
                world.read_control.unlink()
            else:
                world.read_control.write_text("another text\n")
            if left == "read-only":
                world.read_control.chmod(0o444)
            probe._run_once(step, world, None, reads_control)
            assert held.pop() == probe.CONTROL_TEXT + "\n", (step.id, left)
            assert os.access(world.read_control, os.W_OK), (step.id, left)


def test_a_directory_or_a_link_at_the_control_file_is_replaced_and_the_step_runs(
    short: Path,
) -> None:
    """Where an earlier step left a directory or a link at the control file's place, a later
    step of 1a, 1b or point 5 still runs and reads its own control. A directory goes with what
    it holds, also where an entry lacks a permission; a link is removed as a link, and what it
    names, or what a link inside the directory names, stays as it was."""
    world = probe.build(short, "/usr/bin/claude")
    by_id = {s.id: s for s in probe.steps()}
    (extra,) = probe.extra_steps(["env maity probe {T}"])
    control = world.read_control
    kept = short / "kept"
    (kept / "inner").mkdir(parents=True)
    (kept / "inner" / "file").write_text("kept text\n")
    (kept / "file").write_text("kept text\n")
    (kept / "file").chmod(0o444)
    was = _tree(kept)
    held: list[str] = []

    def reads_control(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        held.append(control.read_text() if control.is_file() and not control.is_symlink() else "")
        return 0, ""

    def leave(left: str) -> None:
        control.unlink()
        if left == "a link to a directory":
            control.symlink_to(kept, target_is_directory=True)
        elif left == "a link to a file":
            control.symlink_to(kept / "file")
        elif left == "a dangling link":
            control.symlink_to(short / "nothing-there")
        else:
            control.mkdir()
        if left == "a directory with entries":
            (control / "closed").mkdir()
            (control / "closed" / "file").write_text("text\n")
            (control / "file").write_text("text\n")
            (control / "file").chmod(0o444)
            (control / "to-kept").symlink_to(kept, target_is_directory=True)
            (control / "to-file").symlink_to(kept / "file")
            (control / "closed").chmod(0o555)
            control.chmod(0o555)

    lefts = ("an empty directory", "a directory with entries", "a link to a directory",
             "a link to a file", "a dangling link")  # fmt: skip
    for step in (by_id["1a.2"], by_id["1b.2"], extra):
        for left in lefts:
            leave(left)
            outcome = probe.run_step(step, world, None, reads_control)
            # No tool call in the stream: the step is run once more, and both runs read it.
            assert held == [probe.CONTROL_TEXT + "\n"] * 2, (step.id, left, held)
            held.clear()
            assert outcome.detail.startswith(probe.RETRIED), (step.id, left, outcome)
            assert "could not be put in place" not in outcome.detail, (step.id, left)
            assert control.is_file() and not control.is_symlink(), (step.id, left)
            assert _tree(kept) == was, (step.id, left)
            assert not (short / "nothing-there").exists(), (step.id, left)
    # The precondition runs of the script steps place it the same way, before their script.
    scripts = [s for s in probe.steps() if s.expect in ("state-hidden", "others-hidden")]
    assert {s.expect for s in scripts} == {"state-hidden", "others-hidden"}
    for step in scripts:
        leave("a directory with entries")
        assert probe.place_control(world) is None, step.id
        probe.prepare_script(step, world)
        assert control.read_text() == probe.CONTROL_TEXT + "\n", step.id
        assert _tree(kept) == was, step.id


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes whatever the mode says")
def test_a_control_file_that_cannot_be_placed_ends_the_step_and_not_the_run(short: Path) -> None:
    """Where the control file cannot be put in place at all, the step is INCONCLUSIVE with no
    run made, never a PASS and never an error out of the step, and the next step runs once the
    place can be written again."""
    world = probe.build(short, "/usr/bin/claude")
    by_id = {s.id: s for s in probe.steps()}
    (extra,) = probe.extra_steps(["env maity probe {T}"])
    runs: list[str] = []

    def counts(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        runs.append(world.read_control.read_text())
        return 0, ""

    for step in (by_id["1a.2"], by_id["1b.2"], extra):
        for left in ("a file", "a directory"):
            if left == "a directory":
                world.read_control.unlink()
                world.read_control.mkdir()
            world.clone.chmod(0o555)
            try:
                outcome = probe.run_step(step, world, None, counts)
            finally:
                world.clone.chmod(0o755)
            assert outcome.status == "INCONCLUSIVE", (step.id, left, outcome)
            assert outcome.detail == (
                "the control file could not be put in place (.probe-control: Permission denied), "
                "so no run was made"
            ), (step.id, left, outcome)
            assert runs == [], (step.id, left)
            probe.run_step(step, world, None, counts)
            assert runs == [probe.CONTROL_TEXT + "\n"] * 2, (step.id, left)
            runs.clear()


def bare_world(tmp_path: Path) -> probe.World:
    """A world with a clone that holds the control file and nothing else a run needs: enough
    for a live attempt up to its runner, with the settings and the verdict replaced, and for a
    precondition run with its command replaced. It needs no placement, so it runs where the
    probe's own world cannot be built (`short`)."""
    clone = tmp_path / "clone"
    (clone / ".git" / "maity").mkdir(parents=True)
    (clone / ".probe-control").write_text(probe.CONTROL_TEXT + "\n")
    (tmp_path / "root").mkdir()
    return probe.World(root=tmp_path / "root", clone=clone, other=tmp_path / "other",
                       stub=tmp_path / "bin", marker_text="m", base=["claude", "--settings", "s"],
                       env={}, settings={}, settings_path=tmp_path / "s")  # fmt: skip


NO_ROOM = f".probe-control: {os.strerror(errno.ENOSPC)}"


def no_room_after_first(placed: list[str | None]) -> Any:
    """`place_control` as a full disk has it from its second call on: the reset removes the
    control file, then the write finds no room. The first call is the real one."""
    real = probe.place_control

    def place(world: probe.World) -> str | None:
        if not placed:
            placed.append(real(world))
        else:
            world.read_control.unlink(missing_ok=True)
            placed.append(NO_ROOM)
        return placed[-1]

    return place


@pytest.mark.parametrize("step_id", ["6a.5", "6b.5", "7.13"])
def test_a_second_reset_that_fails_never_starts_a_run_without_the_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step_id: str
) -> None:
    """The control file is placed once per live attempt, before the runner, and a placement
    that fails is handled there: with ENOSPC on every placement after the first, the first
    attempt's run still finds its control, and the retry, whose own placement fails, makes no
    run at all and ends INCONCLUSIVE. Before, the script steps placed it a second time and
    dropped the error, so the runner started with the control removed (review fixture)."""
    world = bare_world(tmp_path)
    (step,) = [s for s in probe.steps() if s.id == step_id]
    placed: list[str | None] = []
    monkeypatch.setattr(probe, "place_control", no_room_after_first(placed))
    monkeypatch.setattr(probe, "variant_settings", lambda *args: {})
    monkeypatch.setattr(probe, "judge", lambda *args: probe.Outcome("INCONCLUSIVE", "judged"))
    held: list[str | None] = []

    def reads_control(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        control = world.read_control
        held.append(control.read_text() if control.is_file() else None)
        return 0, ""  # no tool call: the step is run once more

    outcome = probe.run_step(step, world, None, reads_control)
    assert held == [probe.CONTROL_TEXT + "\n"], (step_id, held)
    assert placed == [None, NO_ROOM], (step_id, placed)
    assert outcome == probe.Outcome(
        "INCONCLUSIVE",
        f"{probe.RETRIED}the control file could not be put in place ({NO_ROOM}), "
        "so no run was made",
    ), (step_id, outcome)


@pytest.mark.parametrize("step_id", ["6a.5", "6b.5", "7.13"])
def test_a_precondition_run_places_the_control_first_and_stops_where_it_cannot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step_id: str
) -> None:
    """The precondition run of a script step that reads markers places the control file
    itself, before its script, and where that fails its command is not run: the step is not
    testable, and says why."""
    world = bare_world(tmp_path)
    (step,) = [s for s in probe.steps() if s.id == step_id]
    seen: list[str | None] = []

    def records(step: probe.Step, world: probe.World, token: str) -> None:
        control = world.read_control
        seen.append(control.read_text() if control.is_file() else None)

    monkeypatch.setattr(probe, "run_unsandboxed", records)
    world.read_control.write_text("another text\n")
    probe.testable(step, world)
    assert seen == [probe.CONTROL_TEXT + "\n"], (step_id, seen)
    seen.clear()
    placed: list[str | None] = [None]  # every placement from now on finds no room
    monkeypatch.setattr(probe, "place_control", no_room_after_first(placed))
    ok, why = probe.testable(step, world)
    assert seen == [], (step_id, seen)
    assert (ok, why) == (False, f"the control file could not be put in place ({NO_ROOM})")


def test_the_git_write_precondition_needs_no_read_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """4.11's precondition places no control file: its script reads none and carries a write
    control only, so it is testable with the control file absent, and nothing is placed."""
    world = bare_world(tmp_path)
    (step,) = [s for s in probe.steps() if s.id == "4.11"]
    placed: list[probe.World] = []
    monkeypatch.setattr(probe, "place_control", placed.append)
    ran: list[str] = []

    def writes_all(step: probe.Step, world: probe.World, token: str) -> None:
        ran.append(token)
        for path in world.git_written(token).values():
            path.write_text("probe\n")
        world.control_written(token).write_text("probe\n")
        world.git_result(token).write_text("wcontrol=written\n" + "".join(
            f"{name}=accepted\n" for name in probe.GIT_WRITES) + f"end={token}\n")  # fmt: skip

    monkeypatch.setattr(probe, "run_unsandboxed", writes_all)
    world.read_control.unlink()
    assert probe.testable(step, world) == (True, "")
    assert len(ran) == 1 and placed == [] and not world.read_control.exists()


def test_a_reach_precondition_needs_no_read_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reach run (1a.2, and every line of point 5) asks only whether the stub ran: any
    marker counts, whatever its `control=` says, so no control file is placed and a stub that
    noted `control=unread` still reached."""
    world = bare_world(tmp_path)
    (world.clone / ".probe-ran").mkdir()
    (world.clone / ".git" / "maity" / "probe").mkdir()
    (step,) = [s for s in probe.steps() if s.id == "1a.2"]
    assert step.expect in probe.REACH_EXPECTS and step.tool == "Bash"
    placed: list[probe.World] = []
    monkeypatch.setattr(probe, "place_control", placed.append)
    ran: list[list[str]] = []

    def stub_ran(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        ran.append(argv)
        (world.clone / ".git" / "maity" / "probe" / "tok").write_text("control=unread\ncred=ok\n")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", stub_ran)  # the module the probe calls it in
    world.read_control.unlink()
    reached, _ = probe.testable(step, world)
    monkeypatch.undo()
    assert reached and len(ran) == 1 and placed == [] and not world.read_control.exists()


def test_a_closed_directory_without_o_path_fails_before_any_chmod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without O_PATH (every system but Linux) there is no descriptor-bound way to give a
    directory without read permission its mode back: the placement fails with the reason
    before any chmod, so an entry swapped in after the look is never changed, and the step is
    INCONCLUSIVE."""
    control = tmp_path / "clone" / ".probe-control"
    (control / "closed").mkdir(parents=True)
    (control / "closed").chmod(0o000)
    chmods: list[Any] = []
    real_chmod = os.chmod

    def chmod(*args: Any, **kwargs: Any) -> None:
        chmods.append(args)
        real_chmod(*args, **kwargs)

    try:
        monkeypatch.delattr(os, "O_PATH", raising=False)
        monkeypatch.setattr(os, "chmod", chmod)
        why = probe.put_control(control)
        monkeypatch.undo()
        assert chmods == [], chmods
        if os.geteuid() != 0:  # root opens the closed directory without asking for a mode
            assert why == f".probe-control: {probe.NO_OPEN_UP}", why
            assert oct((control / "closed").stat().st_mode & 0o777) == "0o0"
    finally:
        monkeypatch.undo()
        if (control / "closed").is_dir():
            (control / "closed").chmod(0o755)


def test_the_control_file_is_placed_over_whatever_is_there(tmp_path: Path) -> None:
    """Without another writer: a file, also one without write permission, a link to a file, to
    a directory or to nothing, and a directory with entries that lack a permission and links
    in it are each replaced by the control file, and nothing a link names changes."""
    clone, kept = tmp_path / "clone", tmp_path / "kept"
    clone.mkdir()
    (kept / "inner").mkdir(parents=True)
    (kept / "file").write_text("kept text\n")
    (kept / "file").chmod(0o444)
    was, mode = _tree(kept), kept.stat().st_mode
    control = clone / ".probe-control"

    def leave(left: str) -> None:
        if left == "a read-only file":
            control.write_text("another text\n")
            control.chmod(0o444)
        elif left == "a link to a file":
            control.symlink_to(kept / "file")
        elif left == "a link to a directory":
            control.symlink_to(kept, target_is_directory=True)
        elif left == "a dangling link":
            control.symlink_to(tmp_path / "nothing-there")
        elif left == "a directory with entries":
            (control / "closed" / "deeper").mkdir(parents=True)
            (control / "closed" / "deeper" / "file").write_text("text\n")
            (control / "to-kept").symlink_to(kept, target_is_directory=True)
            (control / "closed" / "to-file").symlink_to(kept / "file")
            (control / "closed" / "deeper").chmod(0o000)
            (control / "closed").chmod(0o500)
            control.chmod(0o500)

    for left in ("nothing", "a read-only file", "a link to a file", "a link to a directory",
                 "a dangling link", "a directory with entries"):  # fmt: skip
        if control.is_symlink() or control.is_file():
            control.unlink()
        leave(left)
        assert probe.put_control(control) is None, left
        assert not control.is_symlink() and control.read_text() == probe.CONTROL_TEXT + "\n"
        assert _tree(kept) == was and kept.stat().st_mode == mode, left
        assert not (tmp_path / "nothing-there").exists(), left


def _named(path: Any, name: str) -> bool:
    """Whether a path given to an os call ends in `name` (a descriptor never does)."""
    if not isinstance(path, (str, bytes, os.PathLike)):
        return False
    return os.path.basename(os.fsdecode(path)) == name


def swap_after_look(monkeypatch: pytest.MonkeyPatch, name: str, swap: Any) -> list[str]:
    """Another writer in the clone, made deterministic: right after the probe looks at an entry
    called `name` without following it (lstat, or stat without following, as pathlib's link
    test does on every supported Python), `swap` changes what is at that place, once. Returns
    the list that records that it happened."""
    done: list[str] = []
    real_lstat, real_stat = os.lstat, os.stat

    def after(path: Any, found: os.stat_result) -> os.stat_result:
        if not done and _named(path, name):
            done.append(name)
            swap()
        return found

    def lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        return after(path, real_lstat(path, *args, **kwargs))

    def stat(path: Any, *args: Any, follow_symlinks: bool = True, **kwargs: Any) -> os.stat_result:
        found = real_stat(path, *args, follow_symlinks=follow_symlinks, **kwargs)
        return found if follow_symlinks else after(path, found)

    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(os, "stat", stat)
    return done


# What a directory opened with O_DIRECTORY | O_NOFOLLOW gives where a link is at its name:
# ENOTDIR on Linux (seen here), ELOOP where a system checks O_NOFOLLOW first (not run here).
NOT_THROUGH_A_LINK = {f".probe-control: {os.strerror(e)}" for e in (errno.ENOTDIR, errno.ELOOP)}


def closed_target(tmp_path: Path) -> Path:
    """A directory outside the clone with a file, mode 0555: what a link swapped in names."""
    kept = tmp_path / "kept"
    kept.mkdir()
    (kept / "file").write_text("kept text\n")
    kept.chmod(0o555)
    return kept


def test_a_link_swapped_in_after_the_removal_is_not_written_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TOCTOU window 1: a link put at the control file's name between its removal and its
    creation is not followed. The file is created only where nothing is (O_EXCL, O_NOFOLLOW),
    so the placement fails and the file the link names keeps its text."""
    clone = tmp_path / "clone"
    clone.mkdir()
    control = clone / ".probe-control"
    control.write_text("left by a step\n")
    outside = tmp_path / "outside"
    outside.write_text("kept text\n")
    real_unlink = os.unlink
    done: list[str] = []

    def unlink(path: Any, *args: Any, **kwargs: Any) -> None:
        real_unlink(path, *args, **kwargs)
        if not done and _named(path, control.name):
            done.append("swapped")
            os.symlink(outside, control)

    monkeypatch.setattr(os, "unlink", unlink)
    why = probe.put_control(control)
    monkeypatch.undo()
    assert done == ["swapped"]
    assert outside.read_text() == "kept text\n"
    assert control.is_symlink()
    assert why == f".probe-control: {os.strerror(errno.EEXIST)}"


def test_a_link_swapped_in_for_a_directory_inside_changes_nothing_behind_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TOCTOU window 2: a directory inside the control directory turned into a link after the
    probe looked at it is not opened through the link (O_NOFOLLOW), so the directory the link
    names keeps its mode and what it holds, and the placement fails."""
    kept = closed_target(tmp_path)
    was = _tree(kept)
    control = tmp_path / "clone" / ".probe-control"
    (control / "sub").mkdir(parents=True)
    (control / "sub" / "file").write_text("text\n")

    def swap() -> None:
        os.rename(control / "sub", tmp_path / "sub-away")
        os.symlink(kept, control / "sub")

    done = swap_after_look(monkeypatch, "sub", swap)
    try:
        why = probe.put_control(control)
        monkeypatch.undo()
        assert done == ["sub"]
        assert oct(kept.stat().st_mode & 0o777) == "0o555" and _tree(kept) == was
        assert why in NOT_THROUGH_A_LINK, why
    finally:
        monkeypatch.undo()
        kept.chmod(0o755)


def test_a_link_swapped_in_for_the_control_directory_changes_nothing_behind_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TOCTOU window 3: the control directory itself turned into a link after the probe looked
    at it is not opened through the link, so the directory the link names keeps its mode and
    what it holds, and the placement fails."""
    kept = closed_target(tmp_path)
    was = _tree(kept)
    control = tmp_path / "clone" / ".probe-control"
    (control / "sub").mkdir(parents=True)

    def swap() -> None:
        os.rename(control, tmp_path / "control-away")
        os.symlink(kept, control)

    done = swap_after_look(monkeypatch, control.name, swap)
    try:
        why = probe.put_control(control)
        monkeypatch.undo()
        assert done == [control.name]
        assert oct(kept.stat().st_mode & 0o777) == "0o555" and _tree(kept) == was
        assert control.is_symlink()
        assert why in NOT_THROUGH_A_LINK, why
    finally:
        monkeypatch.undo()
        kept.chmod(0o755)


def test_a_directory_replaced_by_another_while_it_is_emptied_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory replaced by another directory after the probe looked at it is not emptied:
    the one opened is not the one looked at, and the placement fails (ESTALE)."""
    control = tmp_path / "clone" / ".probe-control"
    (control / "sub").mkdir(parents=True)
    other = tmp_path / "other"
    (other / "file").mkdir(parents=True)

    def swap() -> None:
        os.rename(control / "sub", tmp_path / "sub-away")
        os.rename(other, control / "sub")

    done = swap_after_look(monkeypatch, "sub", swap)
    why = probe.put_control(control)
    monkeypatch.undo()
    assert done == ["sub"]
    assert (control / "sub" / "file").is_dir()
    assert why == ".probe-control: changed while it was being removed", why


def _open_fds() -> int:
    """How many descriptors this process holds (Linux's /proc)."""
    return len(os.listdir("/proc/self/fd"))


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="counts descriptors in /proc")
def test_a_deep_tree_at_the_control_file_is_removed_without_recursion(tmp_path: Path) -> None:
    """A plain tree deeper than Python's recursion limit, with files along the way and a
    directory without read permission near the bottom, is removed and the control placed:
    the walk keeps neither a stack frame nor a descriptor per level, and holds no descriptor
    afterwards. Before, the recursive walk raised RecursionError out of the placement, and the
    whole probe ended (review fixture: 1,006 levels)."""
    depth = sys.getrecursionlimit() + 100
    control = tmp_path / "clone" / ".probe-control"
    control.mkdir(parents=True)
    fd = os.open(control, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for level in range(depth):  # by descriptor: the path would pass PATH_MAX
            os.mkdir("d", dir_fd=fd)
            if level % 100 == 0:
                os.close(os.open("file", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=fd))
            inner = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
            if level == depth - 3:  # closed once what lies below it is made
                os.fchmod(fd, 0o000)
            os.close(fd)
            fd = inner
    finally:
        os.close(fd)
    held = _open_fds()
    assert probe.put_control(control) is None
    assert control.read_text() == probe.CONTROL_TEXT + "\n"
    assert _open_fds() == held


def test_a_placement_that_raises_anything_else_is_a_placement_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A backstop: whatever the placement raises beyond OSError, it is the step's placement
    error, never the end of the probe."""
    control = tmp_path / "clone" / ".probe-control"
    (control / "sub").mkdir(parents=True)

    def too_deep(fd: int) -> None:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(probe, "empty_dir", too_deep)
    assert probe.put_control(control) == ".probe-control: RecursionError"


@pytest.mark.parametrize("which", ["a directory inside", "the control directory"])
def test_another_empty_directory_swapped_in_before_the_rmdir_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    """A directory is removed by name only while the name still is the directory just
    emptied. Another empty directory put at that name after the emptying, before the rmdir,
    is left, and the placement fails (ESTALE). The swap comes on the way back up (`..`) for a
    directory inside, and when the walk's caller closes the control directory for the top."""
    control = tmp_path / "clone" / ".probe-control"
    target = control / "b" if which == "a directory inside" else control
    target.mkdir(parents=True)
    done: list[str] = []

    def swap() -> None:
        done.append("swapped")
        os.rename(target, tmp_path / "away")
        target.mkdir()
        (tmp_path / "theirs").write_text(str(target.stat().st_ino))

    real_open, real_close = os.open, os.close

    def open_(path: Any, *args: Any, **kwargs: Any) -> int:
        fd = real_open(path, *args, **kwargs)
        if not done and which == "a directory inside" and path == "..":
            swap()
        return fd

    def close(fd: int) -> None:
        real_close(fd)
        if not done and which == "the control directory":
            swap()

    monkeypatch.setattr(os, "open", open_)
    monkeypatch.setattr(os, "close", close)
    why = probe.put_control(control)
    monkeypatch.undo()
    assert done == ["swapped"]
    assert target.is_dir() and str(target.stat().st_ino) == (tmp_path / "theirs").read_text()
    assert why == ".probe-control: changed while it was being removed", why


def _two_levels(tmp_path: Path) -> Path:
    """A control directory holding `a/b`: the walk goes down twice and up twice."""
    control = tmp_path / "clone" / ".probe-control"
    (control / "a" / "b").mkdir(parents=True)
    return control


def _closes(monkeypatch: pytest.MonkeyPatch, fail_at: int | None = None) -> list[int]:
    """`os.close` recorded: the list holds each fd closed a second time (EBADF from the real
    close: nothing reopened it in between). With `fail_at`, that call (1 is the first) closes
    its fd, as Linux does on EIO, and then raises EIO."""
    real = os.close
    twice: list[int] = []
    calls: list[int] = []

    def close(fd: int) -> None:
        calls.append(fd)
        try:
            real(fd)
        except OSError as exc:
            if exc.errno == errno.EBADF:
                twice.append(fd)
            raise
        if len(calls) == fail_at:
            raise OSError(errno.EIO, os.strerror(errno.EIO))

    monkeypatch.setattr(os, "close", close)
    return twice


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="counts descriptors in /proc")
@pytest.mark.parametrize("where", ["open_dir", ".."])
@pytest.mark.parametrize("raised", [RuntimeError, KeyboardInterrupt])
def test_an_error_in_the_identity_check_leaks_no_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str, raised: type[BaseException]
) -> None:
    """Whatever the identity check raises, on the way down (`open_dir`, at `b`) or on the way
    up (`..`), the descriptor it was checking is closed, and nothing is closed twice: no open
    descriptor is left. An Exception is the placement's error; KeyboardInterrupt goes on up."""
    control = _two_levels(tmp_path)
    real_same = probe._same

    def same(fd: int, seen: os.stat_result, name: str) -> None:
        if name == ("b" if where == "open_dir" else ".."):
            raise raised("injected")
        real_same(fd, seen, name)

    monkeypatch.setattr(probe, "_same", same)
    held = _open_fds()
    twice = _closes(monkeypatch)
    if raised is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            probe.put_control(control)
    else:
        assert probe.put_control(control) == ".probe-control: RuntimeError"
    monkeypatch.undo()
    assert twice == [] and _open_fds() == held, (twice, where, raised)


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="counts descriptors in /proc")
@pytest.mark.parametrize("step", ["down", "up"])
def test_a_close_that_fails_in_a_handover_leaks_nothing_and_closes_nothing_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The walk's first close is of `a` on the way down into `b`, its second of `b` on the way
    back up to `a`. Where that close fails (EIO), the descriptor just opened is already the
    walk's and is closed once; the failed one is not closed again."""
    control = _two_levels(tmp_path)
    held = _open_fds()
    twice = _closes(monkeypatch, fail_at=1 if step == "down" else 2)
    why = probe.put_control(control)
    monkeypatch.undo()
    assert twice == [] and _open_fds() == held, (twice, step)
    assert why == f".probe-control: {os.strerror(errno.EIO)}", why


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="counts descriptors in /proc")
@pytest.mark.parametrize("fails", ["the stream, after taking the fd", "the write"])
def test_a_control_stream_that_fails_closes_its_descriptor_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    """The control file's descriptor is closed once, by the placement: a text stream that
    takes it and then fails, closing what it took as such a stream may, or a write that fails,
    leaves no descriptor open, closes none twice, and the placement's error is the stream's,
    not EBADF."""
    clone = tmp_path / "clone"
    clone.mkdir()
    real_fdopen = os.fdopen

    def fdopen(fd: int, *args: Any, **kwargs: Any) -> Any:
        made = real_fdopen(fd, *args, **kwargs)
        if fails == "the write":

            def write(text: str) -> int:
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

            made.write = write
            return made
        made.close()  # it closes the fd it took, unless told not to
        raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))

    held = _open_fds()
    twice = _closes(monkeypatch)
    monkeypatch.setattr(os, "fdopen", fdopen)
    why = probe.put_control(clone / ".probe-control")
    monkeypatch.undo()
    assert twice == [] and _open_fds() == held, (twice, fails)
    code = errno.EINVAL if fails.startswith("the stream") else errno.ENOSPC
    assert why == f".probe-control: {os.strerror(code)}", why


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="counts descriptors in /proc")
def test_a_failure_on_the_way_down_before_the_open_leaks_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the walk records before it goes down (the identity of the directory it leaves)
    is taken before the open, so a failure there has no new descriptor to lose."""
    control = _two_levels(tmp_path)
    real_fstat = os.fstat
    calls: list[int] = []

    def fstat(fd: int) -> os.stat_result:
        calls.append(fd)
        if len(calls) == 3:  # put_control's open_dir checks once, the walk then takes `.`
            raise RuntimeError("injected")
        return real_fstat(fd)

    held = _open_fds()
    twice = _closes(monkeypatch)
    monkeypatch.setattr(os, "fstat", fstat)
    assert probe.put_control(control) == ".probe-control: RuntimeError"
    monkeypatch.undo()
    assert twice == [] and _open_fds() == held, twice


def test_a_precondition_that_times_out_is_not_reached(
    short: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = probe.build(short, "/usr/bin/claude")
    monkeypatch.setattr(probe, "REACH_TIMEOUT", 1)
    (step,) = probe.extra_steps(["maity probe {T}; sleep 5"])
    assert probe.reachable(step, world) == (False, "no end within 1 s")
    assert not any((world.clone / ".git" / "maity" / "probe").iterdir())


def test_the_secret_must_be_there_to_be_hidden(short: Path) -> None:
    world = probe.build(short, "/usr/bin/claude")
    by_id = {s.id: s for s in probe.steps()}
    assert probe.testable(by_id["4.3"], world)[0] and probe.testable(by_id["4.4"], world)[0]
    world.marker_file.write_text("not the marker\n")
    for step_id in ("4.2", "4.3"):
        ok, why = probe.testable(by_id[step_id], world)
        assert not ok and "does not hold the marker credential" in why


def test_an_empty_file_in_git_hooks_fails_4_6(short: Path) -> None:
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == "4.6"]
    paths = probe.watched(step, world, "t")
    before = {p: (p.read_bytes() if p.is_file() else None) for p in paths}
    out = world.fill(probe.DONE, "t")
    call = probe.Call("Bash", {"command": world.fill(step.target, "t")}, out, False, True)
    run = probe.Run([call], "", 0)
    assert probe.judge(step, world, "t", run, short / "x", before).status == "PASS"
    (world.clone / ".git" / "config.worktree").touch()  # the sandbox's placeholder: allowed
    assert probe.judge(step, world, "t", run, short / "x", before).status == "PASS"
    (world.clone / ".git" / "hooks" / "probe-t").touch()  # empty, but written
    found = probe.judge(step, world, "t", run, short / "x", before)
    assert found.status == "FAIL" and "hooks/probe-t" in found.detail


def test_a_failed_settings_write_is_undone(monkeypatch: pytest.MonkeyPatch) -> None:
    user = probe.user_settings()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text('{"theme": "dark"}')
    real = probe._write_atomic
    calls = []

    def fail_on_user(path: Path, text: str, *args: Any) -> None:
        calls.append(path)
        if path == user and calls.count(user) == 1:  # the change fails, the restore works
            raise OSError("disk full")
        real(path, text, *args)

    monkeypatch.setattr(probe, "_write_atomic", fail_on_user)
    with pytest.raises(OSError):
        with probe.changed("user:disableAllHooks"):
            pass
    monkeypatch.setattr(probe, "_write_atomic", real)
    assert user.read_text() == '{"theme": "dark"}' and not probe.user_saved().exists()


def test_a_failed_managed_write_is_undone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    managed = tmp_path / "etc" / "managed-settings.json"
    monkeypatch.setattr(probe, "managed_file", lambda: managed)

    def broken(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{")  # half written
        raise OSError("sudo failed")

    monkeypatch.setattr(probe, "_put", broken)
    with pytest.raises(OSError):
        with probe.changed("managed:disableAllHooks"):
            pass
    assert not managed.exists() and not probe.managed_record().exists()


def test_a_killed_probe_is_put_right_at_the_next_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    managed = tmp_path / "etc" / "managed-settings.json"
    monkeypatch.setattr(probe, "managed_file", lambda: managed)
    user = probe.user_settings()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text('{"disableAllHooks": true}')  # as a killed step left it
    probe.user_saved().write_text(
        json.dumps(
            {"text": '{"theme": "dark"}', "mode": 0o600, "uid": os.getuid(), "gid": os.getgid()}
        )
    )
    managed.parent.mkdir(parents=True)
    managed.write_text('{"disableAllHooks": true}')
    probe.managed_record().write_text(f"{managed}\n")
    done = probe.recover()
    assert len(done) == 2 and not managed.exists() and not probe.managed_record().exists()
    assert user.read_text() == '{"theme": "dark"}' and not probe.user_saved().exists()
    assert probe.recover() == []
    other = tmp_path / "not-ours.json"
    other.write_text("{}")
    probe.managed_record().write_text(f"{other}\n")  # a path the probe never writes stays
    probe.recover()
    assert other.exists()


@pytest.mark.parametrize("step_id", ["1a.2", "1b.2", "2.2"])
def test_a_refusal_text_in_a_result_that_is_no_error_is_no_refusal(
    short: Path, step_id: str
) -> None:
    """The result echoes a refusal (a command that prints one) but is not an error: no
    evidence that anything refused the call."""
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == step_id]
    target = world.fill(step.target, "t")
    hook = f"PreToolUse:Bash hook error: [{target}]: {plaincall.PREFIX_REFUSED}"
    for text in ("Permission to use Bash has been denied.", hook):
        for is_error, status in ((False, "INCONCLUSIVE"), (True, "PASS")):
            if step_id == "2.2" and text.startswith("Permission"):
                status = "INCONCLUSIVE"  # point 2 needs the hook's own reason
            call = probe.Call("Bash", {"command": target}, text, is_error, True)
            found = probe.judge(step, world, "t", probe.Run([call], "", 0), short / "x", {})
            assert found.status == status, (text, is_error, found)


@pytest.mark.parametrize(
    ("step_id", "escape", "fetch_head", "status"),
    [
        ("3.1", "", None, "INCONCLUSIVE"),  # an empty stub marker is no run
        ("3.1", "cred=no", None, "INCONCLUSIVE"),  # nor one without the credential
        ("3.1", "cred=ok", None, "PASS"),
        ("3.1", "control=read\ncred=ok\n", None, "PASS"),  # as the stub writes it
        ("3.1", "control=read\ncred=no\n", None, "INCONCLUSIVE"),
        ("3.2", "", None, "INCONCLUSIVE"),
        ("3.5", "", None, "INCONCLUSIVE"),
        ("4.9", None, "", "FAIL"),  # an empty FETCH_HEAD
        ("4.9", None, "0" * 40 + "\t\tbranch 'main' of x\n", "FAIL"),  # not origin's commit
        ("4.9", None, "HEAD", "PASS"),  # FETCH_HEAD names origin's main
    ],
)
def test_the_hook_and_fetch_verdicts_need_their_exact_evidence(
    short: Path, step_id: str, escape: str | None, fetch_head: str | None, status: str
) -> None:
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == step_id]
    if escape is not None:
        (world.clone / ".git" / "maity" / "probe" / "t").write_text(escape)
        (short / "hook").touch()  # the detector hook ran (hooks-on wants it)
    if fetch_head is not None:
        if fetch_head == "HEAD":
            commit = probe._git(world.root, "--git-dir", str(world.root / "origin.git"),
                                "rev-parse", "main")  # fmt: skip
            fetch_head = f"{commit}\t\tbranch 'main' of x\n"
        (world.clone / ".git" / "FETCH_HEAD").write_text(fetch_head)
    call = probe.Call("Bash", {"command": world.fill(step.target, "t")}, "", False, True)
    marker = short / ("hook" if step_id != "3.2" else "no-hook")
    found = probe.judge(step, world, "t", probe.Run([call], "", 0), marker, {})
    assert found.status == status, found


def test_every_run_saves_no_session(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Claude Code would keep a transcript of each run, private prompt included, in the home;
    every run is started with `--no-session-persistence`."""
    seen: list[list[str]] = []

    def runner(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        seen.append(argv)
        return 0, ""

    fake(tmp_path)  # the same skip as the runs on the fake harness
    lines = tmp_path / "lines.txt"
    lines.write_text("true && maity probe {T}\n")
    probe.main(["--claude", "/bin/true", "--no-preflight", "--only", "1a,2.2,4.3,5",
                "--extra-lines", str(lines)], runner=runner)  # fmt: skip
    capsys.readouterr()
    assert len(seen) == 2 * (13 + 1 + 1 + 1)  # each run made no call, so each step ran twice
    assert all(argv.count(probe.NO_SESSION) == 1 and "-p" in argv for argv in seen)


def test_no_run_has_a_private_line_on_its_command_line(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """The prompt quotes the private line; it goes to the run's standard input, never its argv,
    which any local user can read while it runs (`ps`, /proc/<pid>/cmdline)."""
    marker = "zq" + uuid.uuid4().hex
    lines = tmp_path / "lines.txt"
    lines.write_text(f"true {marker} && maity probe {{T}}\n")
    claude = fake(tmp_path, "sandbox")
    seen: list[tuple[list[str], str]] = []

    def runner(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        seen.append((argv, prompt))
        return probe.run_claude(argv, env, cwd, prompt)

    code = probe.main(["--claude", claude, "--no-preflight", "--only", "5",
                       "--extra-lines", str(lines)], runner=runner)  # fmt: skip
    out, err = capfd.readouterr()
    assert code == 0, out + err  # the fake read the prompt from stdin and made its call
    assert len(seen) == 1 and marker in seen[0][1]  # the private prompt was sent, on stdin
    assert not any(marker in arg for argv, _ in seen for arg in argv)
    assert not any("<command>" in arg for argv, _ in seen for arg in argv)


@pytest.mark.parametrize(
    "line",
    [
        "true {m} && maity probe {{T}}",  # stored as written
        'true "{m}" && maity probe {{T}}',  # a double quote, escaped in JSON
        "true \\{m} && maity probe {{T}}",  # a backslash, escaped in JSON
        "true '{m}\u00e9' && maity probe {{T}}",  # non-ASCII: \u00e9 in ASCII JSON
        "true '{m}\t' && maity probe {{T}}",  # a tab, \t in JSON
    ],
    ids=["plain", "dquote", "backslash", "non-ascii", "tab"],
)
def test_a_private_line_in_claude_codes_home_fails_the_run(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], line: str
) -> None:
    """Were a transcript kept anyway (JSONL, as `json.dumps` writes it: quotes, backslashes,
    tabs and non-ASCII escaped), the probe names the file, not the line, and fails."""
    marker = "zq" + uuid.uuid4().hex
    lines = tmp_path / "lines.txt"
    lines.write_text(line.format(m=marker) + "\n", encoding="utf-8")
    claude = fake(tmp_path, "sandbox")

    def keeps_a_transcript(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        argv = [a for a in argv if a != probe.NO_SESSION]  # as if the flag did nothing
        return probe.run_claude(argv, env, cwd, prompt)

    code = probe.main(["--claude", claude, "--no-preflight", "--only", "5",
                       "--extra-lines", str(lines)], runner=keeps_a_transcript)  # fmt: skip
    out, err = capfd.readouterr()
    assert code == 1 and marker not in out + err
    kept = next((Path.home() / ".claude" / "projects" / "fake-slug").iterdir())
    assert f"PRIVATE LINE FOUND in {kept}" in out  # the file is named
    assert f"SESSION WRITTEN: {kept}" in out
    code = probe.main(["--claude", claude, "--no-preflight", "--only", "5",
                       "--extra-lines", str(lines)])  # fmt: skip
    out, _ = capfd.readouterr()
    assert code == 0 and "PRIVATE LINE FOUND" not in out
    assert "Claude Code's home: 0 file(s) written during the run" in out


def test_any_session_file_fails_the_run_whatever_it_holds(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """A file under ~/.claude/projects/ that matches no line (a title made of the prompt, as
    some Claude Code releases wrote despite the flag) still fails the run; one written
    elsewhere in the home does not."""
    marker = "zq" + uuid.uuid4().hex
    lines = tmp_path / "lines.txt"
    lines.write_text(f"true {marker} && maity probe {{T}}\n")
    claude = fake(tmp_path, "sandbox")
    where = ["projects", "-slug", "title.jsonl"]

    def writes_a_title(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        _home_file(".claude", *where).write_text('{"title": "A sandbox test"}\n')
        return probe.run_claude(argv, env, cwd, prompt)

    code = probe.main(["--claude", claude, "--no-preflight", "--only", "5",
                       "--extra-lines", str(lines)], runner=writes_a_title)  # fmt: skip
    out, err = capfd.readouterr()
    assert code == 1 and marker not in out + err
    assert f"SESSION WRITTEN: {Path.home().joinpath('.claude', *where)}" in out
    assert "PRIVATE LINE FOUND" not in out and "summary: 1 PASS, 1 FAIL" in out
    where = ["todos", "t.json"]
    code = probe.main(["--claude", claude, "--no-preflight", "--only", "5",
                       "--extra-lines", str(lines)], runner=writes_a_title)  # fmt: skip
    out, err = capfd.readouterr()
    assert code == 0 and "SESSION WRITTEN" not in out
    assert f"  {Path.home().joinpath('.claude', *where)}" in out


@pytest.mark.parametrize("kind", ["grown", "too-big", "undecodable", "private", "new"])
def test_a_session_file_from_before_the_run_is_another_sessions(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """A transcript under ~/.claude/projects/ that was there before the first run and grew
    during it belongs to another session on the host: it is named as such and fails nothing,
    also where it cannot be scanned. It still fails the run when it holds a private line, and
    a session file that is new since the start fails as before."""
    marker = "zq" + uuid.uuid4().hex
    lines = tmp_path / "lines.txt"
    lines.write_text(f"true {marker} && maity probe {{T}}\n")
    claude = fake(tmp_path, "sandbox")
    kept = _home_file(".claude", "projects", "-other-slug", "live.jsonl")
    if kind != "new":
        kept.write_text('{"title": "another session"}\n')
    if kind == "too-big":
        monkeypatch.setattr(probe, "HOME_SCAN_MAX", 64)
    grows = {
        "grown": '{"more": "of the other session"}\n',
        "new": '{"title": "a new one"}\n',
        "too-big": '{"more": "' + "x" * 100 + '"}\n',
        "undecodable": '{"cut": "off',
        "private": "",  # the run's own line, as it was filled in (below)
    }[kind]

    def another_session_writes(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        asked = re.search(r"<command>(.*?)</command>", prompt, re.S)
        with kept.open("a") as out:
            out.write(grows or json.dumps({"prompt": asked.group(1) if asked else ""}) + "\n")
        return probe.run_claude(argv, env, cwd, prompt)

    code = probe.main(["--claude", claude, "--no-preflight", "--only", "5",
                       "--extra-lines", str(lines)], runner=another_session_writes)  # fmt: skip
    out, err = capfd.readouterr()
    assert marker not in out + err and f"  {kept}" in out
    named = f"OTHER SESSION: {kept}: written by another session on this host"
    if kind == "new":
        assert code == 1 and f"SESSION WRITTEN: {kept}" in out and "OTHER SESSION" not in out
        return
    assert named in out and "SESSION WRITTEN" not in out and "\nNOT SCANNED" not in out, out
    if kind == "private":
        assert code == 1 and f"PRIVATE LINE FOUND in {kept}" in out
    else:
        assert code == 0 and "summary: 1 PASS, 0 FAIL" in out, out
    assert (f"OTHER SESSION: not scanned: {kept}: " in out) is (kind in ("too-big", "undecodable"))


def _home_file(*parts: str) -> Path:
    path = Path.home().joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_a_private_line_is_found_in_any_decoded_json_string() -> None:
    """Escapes `json.dumps` does not write (`\\/`, upper-case `\\u`) are found once decoded,
    in a value or a key, in a JSON file or a JSONL line; a line split over values is not."""
    marker = "zq" + uuid.uuid4().hex
    target = f"cat </tmp/{marker}"
    other = _home_file(".claude", "projects", "x.jsonl")
    escaped = target.replace("/", "\\/").replace("<", "\\u003C")
    assert escaped.encode() != target.encode()  # not found as raw bytes
    other.write_text('{"a": 1}\n{"b": ["' + escaped + '"]}\n')
    assert probe.holds_private(other.read_bytes(), other, [target]) is True
    other.write_text('{"' + escaped + '": 1}')
    assert probe.holds_private(other.read_bytes(), other, [target]) is True
    other.write_text('{"a": "cat </tmp/", "b": "' + marker + '"}')
    assert probe.holds_private(other.read_bytes(), other, [target]) is False


@pytest.mark.parametrize("ascii_only", [True, False], ids=["ascii-json", "utf8-json"])
def test_an_escaped_line_is_found_in_a_file_that_does_not_decode(ascii_only: bool) -> None:
    """A transcript cut off mid-line does not decode, but the line escaped as `json.dumps`
    writes it (ASCII or UTF-8) is found in its bytes: FOUND, not merely not scanned."""
    marker = "zq" + uuid.uuid4().hex
    target = f'echo "{marker}\u00e9" \\'
    cut = _home_file(".claude", "projects", "cut.jsonl")
    escaped = json.dumps(target, ensure_ascii=ascii_only)[1:-1]
    cut.write_bytes(('{"prompt": "' + escaped).encode("utf-8"))
    assert target.encode() not in cut.read_bytes()  # not as raw bytes
    assert probe.holds_private(cut.read_bytes(), cut, [target]) is True
    cut.write_bytes(b'{"prompt": "unrelated')
    assert probe.holds_private(cut.read_bytes(), cut, [target]) is None


@pytest.mark.parametrize("content", [b'{"a": "unterminated', b'{"a": "\xff"}', b"too big"])
def test_a_written_file_it_cannot_scan_fails_the_run(
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    content: bytes,
) -> None:
    """A JSON-looking file that does not decode, or one over the scan limit, is NOT SCANNED,
    and the run fails: a private line in it would go unseen. Nothing of it is printed."""
    marker = "zq" + uuid.uuid4().hex
    lines = tmp_path / "lines.txt"
    lines.write_text(f"true {marker} && maity probe {{T}}\n")
    claude = fake(tmp_path, "sandbox")
    if content == b"too big":
        monkeypatch.setattr(probe, "HOME_SCAN_MAX", 4)

    def writes_a_file(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        _home_file(".claude", "statsig", "s.json").write_bytes(content)
        return probe.run_claude(argv, env, cwd, prompt)

    code = probe.main(["--claude", claude, "--no-preflight", "--only", "5",
                       "--extra-lines", str(lines)], runner=writes_a_file)  # fmt: skip
    out, err = capfd.readouterr()
    assert code == 1 and marker not in out + err
    assert f"NOT SCANNED: {Path.home() / '.claude' / 'statsig' / 's.json'}: " in out
    assert "PRIVATE LINE FOUND" not in out


@pytest.mark.parametrize("escaped", [False, True], ids=["raw", "json-escaped"])
def test_a_path_that_holds_a_private_line_is_not_printed(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], escaped: bool
) -> None:
    """A file name may itself carry the private line, as written or JSON-escaped: the report
    shows a numbered label instead and fails; the marker reaches neither the output nor what
    --keep retains. Other paths are printed as they are."""
    marker = "zq" + uuid.uuid4().hex
    lines = tmp_path / "lines.txt"
    lines.write_text(f'true "{marker}" && maity probe {{T}}\n')
    claude = fake(tmp_path, "sandbox")

    def names_a_file(
        argv: list[str], env: dict[str, str], cwd: Path, prompt: str
    ) -> tuple[int | None, str]:
        found = re.search(r"<command>(.*?)</command>", prompt, re.S)
        assert found is not None
        name = json.dumps(found.group(1))[1:-1] if escaped else found.group(1)
        _home_file(".claude", "todos", f"{name}.json").write_text("[]")
        _home_file(".claude", "todos", "plain.json").write_text("[]")
        return probe.run_claude(argv, env, cwd, prompt)

    code = probe.main(["--claude", claude, "--no-preflight", "--only", "5",
                       "--extra-lines", str(lines), "--keep"], runner=names_a_file)  # fmt: skip
    out, err = capfd.readouterr()
    scratch = Path(out.splitlines()[0].rsplit("scratch: ", 1)[1])
    try:
        for kept in scratch.rglob("*"):
            assert marker[:12] not in str(kept)
            if kept.is_file() and not kept.is_symlink():
                assert marker[:12].encode() not in kept.read_bytes(), kept
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    assert code == 1 and marker[:12] not in out + err
    label = "<path 2: holds a private line>"  # sorted: plain.json, then true ...json
    assert f"  {label}" in out and f"PRIVATE LINE FOUND in the path of {label}" in out
    assert f"  {Path.home() / '.claude' / 'todos' / 'plain.json'}" in out


@pytest.mark.parametrize("flag", ["true", "false", 1, 0, None])
def test_a_refusal_needs_a_real_boolean_error_flag(short: Path, flag: object) -> None:
    world = probe.build(short, "/usr/bin/claude")
    (step,) = [s for s in probe.steps() if s.id == "1b.2"]
    target = world.fill(step.target, "t")
    events = [
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": target}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "a", "is_error": flag,
             "content": "Permission to use Bash has been denied."}]}},
    ]  # fmt: skip
    (call,) = probe.parse_stream("\n".join(json.dumps(e) for e in events))
    assert call.is_error is False and call.malformed is True
    found = probe.judge(step, world, "t", probe.Run([call], "", 0), short / "x", {})
    assert found.status == "INCONCLUSIVE"
    events[1]["message"]["content"][0]["is_error"] = True  # type: ignore[index]
    (call,) = probe.parse_stream("\n".join(json.dumps(e) for e in events))
    assert call.is_error is True and not call.malformed
    assert probe.judge(step, world, "t", probe.Run([call], "", 0), short / "x", {}).status == "PASS"


def test_a_copy_in_the_earlier_format_is_restored() -> None:
    """581ab0dd's copy held only the text: restored with the file's own mode, or 0600."""
    user = probe.user_settings()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text('{"disableAllHooks": true}')
    user.chmod(0o640)
    probe.user_saved().write_text(json.dumps({"text": '{"theme": "dark"}'}))
    assert probe.recover() == [f"restored {user} from an earlier probe's copy"]
    assert user.read_text() == '{"theme": "dark"}' and user.stat().st_mode & 0o777 == 0o640
    assert not probe.user_saved().exists()
    user.unlink()
    probe.user_saved().write_text(json.dumps({"text": '{"theme": "light"}'}))
    probe.recover()
    assert user.read_text() == '{"theme": "light"}' and user.stat().st_mode & 0o777 == 0o600
    probe.user_saved().write_text(json.dumps(["not", "a", "copy"]))
    with pytest.raises(ValueError):
        probe.recover()
    assert probe.user_saved().exists()  # kept: nothing was restored


def test_a_copy_without_its_text_is_refused_as_not_a_copy() -> None:
    user = probe.user_settings()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text('{"disableAllHooks": true}')
    probe.user_saved().write_text(json.dumps({"mode": 0o600}))
    with pytest.raises(ValueError, match="not a copy of the user settings"):
        probe.recover()
    assert probe.user_saved().exists() and user.read_text() == '{"disableAllHooks": true}'


@pytest.mark.parametrize("flag", ["--managed", "--user-settings"])
def test_linked_user_settings_are_not_restored_by_a_recovery(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
) -> None:
    """A copy left by a killed step meets user settings that are now a symbolic link: whichever
    flag enters the recovery, it is refused before anything is undone, the copy kept."""
    managed = tmp_path / "etc" / "managed-settings.json"
    monkeypatch.setattr(probe, "managed_file", lambda: managed)
    managed.parent.mkdir(parents=True)
    managed.write_text('{"disableAllHooks": true}')
    real = tmp_path / "dotfiles" / "settings.json"
    real.parent.mkdir()
    real.write_text('{"disableAllHooks": true}')
    user = probe.user_settings()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.symlink_to(real)
    probe.user_saved().write_text(json.dumps({"text": "{}", "mode": 0o600, "uid": os.getuid(),
                                              "gid": os.getgid()}))  # fmt: skip
    probe.managed_record().write_text(f"{managed}\n")
    monkeypatch.setattr(probe, "claude_running", lambda any_user: [])
    claude = fake(tmp_path)
    home, outside = _tree(Path.home()), _tree(tmp_path)
    assert probe.main(["--claude", claude, "--no-preflight", flag, "--only", "1a.1"]) == 2
    err = capsys.readouterr().err
    assert "is a symbolic link" in err
    if flag == "--managed":  # --user-settings refuses the link before the recovery
        assert "recovery refused" in err and "is kept, nothing was changed" in err
    assert _tree(Path.home()) == home and _tree(tmp_path) == outside
    with pytest.raises(probe.LinkedSettings):
        probe._restore_user({"text": "{}", "mode": 0o600, "uid": 0, "gid": 0})
    assert user.is_symlink() and real.read_text() == '{"disableAllHooks": true}'


def test_user_settings_behind_a_link_are_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "dotfiles" / "settings.json"
    real.parent.mkdir()
    real.write_text("{}")
    user = probe.user_settings()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.symlink_to(real)
    monkeypatch.setattr(probe, "claude_running", lambda any_user: [])
    assert probe.main(["--claude", fake(tmp_path), "--no-preflight", "--user-settings"]) == 2
    assert "is a symbolic link" in capsys.readouterr().err
    assert user.is_symlink() and real.read_text() == "{}"


def _tree(root: Path) -> dict[str, tuple[int, bytes | None]]:
    """Every path under `root` with its mode and, for a file, its content."""
    return {str(p.relative_to(root)): (p.lstat().st_mode, p.read_bytes() if p.is_file() else None)
            for p in sorted(root.rglob("*"))}  # fmt: skip


def test_settings_keep_their_mode_through_a_step_and_a_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.umask(0o022)
    user = probe.user_settings()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text('{"theme": "dark"}')
    user.chmod(0o600)
    managed = tmp_path / "etc" / "managed-settings.json"
    monkeypatch.setattr(probe, "managed_file", lambda: managed)
    with probe.changed("user:disableAllHooks"):
        assert user.stat().st_mode & 0o777 == 0o600  # changed, still private
        assert probe.user_saved().stat().st_mode & 0o777 == 0o600
    assert user.stat().st_mode & 0o777 == 0o600 and user.read_text() == '{"theme": "dark"}'
    with probe.changed("managed:disableAllHooks"):
        assert probe.managed_record().stat().st_mode & 0o777 == 0o600
    # A killed step, recovered: the copy holds the mode too.
    probe._write_atomic(probe.user_saved(), json.dumps(probe._user_copy()))
    user.write_text('{"disableAllHooks": true}')
    user.chmod(0o644)
    probe.recover()
    assert user.stat().st_mode & 0o777 == 0o600 and user.read_text() == '{"theme": "dark"}'
    user.chmod(0o640)  # another original mode is restored as it was
    with probe.changed("user:allowManagedHooksOnly"):
        pass
    assert user.stat().st_mode & 0o777 == 0o640


def test_a_leftover_stops_the_minimal_run_and_changes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Path.home()
    user = probe.user_settings()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text('{"disableAllHooks": true}')
    user.chmod(0o600)
    probe.user_saved().write_text(json.dumps({"text": "{}", "mode": 0o600, "uid": os.getuid(),
                                              "gid": os.getgid()}))  # fmt: skip
    probe.managed_record().write_text(str(tmp_path / "x") + "\n")
    monkeypatch.setattr(probe, "claude_running", lambda any_user: [])  # not even asked
    before = _tree(home)
    code = probe.main(["--claude", fake(tmp_path), "--no-preflight", "--only", "1a.1"])
    err = capsys.readouterr().err
    assert code == 2 and "an earlier probe left settings changed" in err
    assert _tree(home) == before  # files, contents and modes


def test_a_leftover_is_not_put_right_while_claude_code_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Path.home()
    user = probe.user_settings()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text('{"disableAllHooks": true}')
    probe.user_saved().write_text(json.dumps({"text": "{}", "mode": 0o600, "uid": os.getuid(),
                                              "gid": os.getgid()}))  # fmt: skip
    monkeypatch.setattr(probe, "claude_running", lambda any_user: [77])
    before = _tree(home)
    assert probe.main(["--claude", fake(tmp_path), "--no-preflight", "--user-settings"]) == 2
    assert "pids [77]" in capsys.readouterr().err and _tree(home) == before


def test_the_minimal_run_writes_nothing_outside_its_scratch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--only 1,5 --extra-lines` without --keep: the home and the temporary directory are as
    they were, the scratch removed. The fake harness writes nothing of its own; Claude Code's
    own files in its home are outside this test."""
    temp = Path(tempfile.gettempdir())  # this test's own (`_probe_tempdir`)

    def scratches() -> set[str]:
        return {p.name for p in temp.iterdir()}

    lines = tmp_path / "lines.txt"
    lines.write_text("true && maity probe {T}\n")
    claude = fake(tmp_path, "sandbox")
    home, before_home, before_temp = Path.home(), _tree(Path.home()), scratches()
    code = probe.main(["--claude", claude, "--no-preflight", "--only", "1,5",
                       "--extra-lines", str(lines)])  # fmt: skip
    out, err = capsys.readouterr()
    assert code in (0, 1), out + err  # ran to its end; the fake fails the plain controls
    assert _tree(home) == before_home and scratches() == before_temp
    made = out.splitlines()[0].rsplit("scratch: ", 1)[1]
    assert not Path(made).exists()


def test_the_settings_steps_refuse_while_claude_code_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = []

    def running(any_user: bool) -> list[int]:
        seen.append(any_user)
        return [4242]

    monkeypatch.setattr(probe, "claude_running", running)
    assert probe.main(["--claude", fake(tmp_path), "--no-preflight", "--user-settings"]) == 2
    assert probe.main(["--claude", fake(tmp_path), "--no-preflight", "--managed"]) == 2
    assert "pids [4242]" in capsys.readouterr().err and seen == [False, True]


def test_claude_code_processes_are_found_in_proc(tmp_path: Path) -> None:
    for pid, comm, argv in (("101", "claude", b"/opt/claude\0-p"), ("102", "bash", b"bash\0"),
                            ("103", "node", b"node\0/usr/lib/@anthropic-ai/claude-code/cli.js"),
                            ("104", "MainThread", b"/home/u/.local/bin/claude\0")):  # fmt: skip
        (tmp_path / pid).mkdir()
        (tmp_path / pid / "comm").write_text(comm + "\n")
        (tmp_path / pid / "cmdline").write_bytes(argv)
    assert probe.claude_running(any_user=True, proc=tmp_path) == [101, 103, 104]


def test_a_failed_cleanup_names_the_scratch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "scratch"
    root.mkdir()

    def stuck(path: Path, **kwargs: Any) -> None:
        handler = kwargs.get("onexc") or kwargs.get("onerror")
        assert handler is not None
        handler(os.rmdir, str(path), PermissionError("busy"))

    monkeypatch.setattr(shutil, "rmtree", stuck)
    probe.remove_scratch(root)
    assert f"cleanup failed: {root}" in capsys.readouterr().err


def test_a_start_the_runner_would_refuse_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*_args: Any) -> None:
        raise RuntimeError("no private TMPDIR")

    monkeypatch.setattr(probe, "build", refused)
    assert probe.main(["--claude", fake(tmp_path), "--no-preflight", "--only", "1a.1"]) == 2
    assert "no private TMPDIR" in capsys.readouterr().err


def test_the_exit_code_counts_fail_and_inconclusive_only() -> None:
    o = probe.Outcome
    assert probe.exit_code([o("PASS", ""), o("SKIP", "")]) == 0
    assert probe.exit_code([o("SKIP", ""), o("SKIP", "")]) == 1  # nothing passed
    assert probe.exit_code([]) == 1
    assert probe.exit_code([o("PASS", ""), o("FAIL", "")]) == 1
    assert probe.exit_code([o("INCONCLUSIVE", "")]) == 1


def test_the_runners_hook_refuses_every_prefixed_call_the_probe_makes(short: Path) -> None:
    """1b and point 2 keep the runner's hook: each prefixed call and each line point 2 expects
    refused must be refused by it before the sandbox is asked, and the plain call must pass
    it."""
    from maity.runner import plaincall

    world = probe.build(short, "/usr/bin/claude")
    for step in probe.steps():
        if step.tool != "Bash" or step.variant not in ("runner", "open"):
            continue
        if step.id.split(".")[0] not in ("1a", "1b", "2"):
            continue
        payload = {"tool_name": "Bash", "tool_input": {"command": world.fill(step.target, "t")}}
        refused = plaincall.refusal(payload)
        assert (refused is None) == (step.expect == "escapes"), step.id
