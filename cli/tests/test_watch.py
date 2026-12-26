"""The runner's watch, its pure parts (maity_runner.watch) and its settings (`[limits.watch]`):
docs/api.md §15.7 "A finding", §15.14 "The runner's watch"; card tsk-bzmd0avm4yhb."""

from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
from maity_runner import config, keeper, tmux, watch

MINIMAL = """\
[hub]
url = "https://hub.example"
state_dir = "/srv/state"

[limits]
projects = ["oliver/maity"]
repositories = ["github.com/oliver-zehentleitner/maity"]

[harness.stub]
"""

T0 = 1_800_000_000.0  # a hub time to count from
MIN = 60.0


def parse(extra: str = "") -> config.Config:
    return config.parse(tomllib.loads(MINIMAL + extra), Path("runner.toml"))


def problems(extra: str) -> list[str]:
    with pytest.raises(config.ConfigError) as info:
        parse(extra)
    return info.value.problems


# --- [limits.watch] --------------------------------------------------------------------------


def test_watch_settings_default_to_the_documented_values() -> None:
    found = parse().limits.watch
    assert found == config.Watch(15, 10, 1, 120)
    assert (
        found.not_listening_grace_minutes,
        found.join_within_minutes,
        found.auto_restarts,
        found.retry_window_minutes,
    ) == (15, 10, 1, 120)


def test_an_empty_watch_table_takes_the_defaults() -> None:
    assert parse("\n[limits.watch]\n").limits.watch == config.Watch()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("not_listening_grace_minutes", 1),
        ("not_listening_grace_minutes", 1440),
        ("join_within_minutes", 1),
        ("join_within_minutes", 120),
        ("auto_restarts", 0),
        ("auto_restarts", 3),
        ("retry_window_minutes", 10),
        ("retry_window_minutes", 1440),
    ],
)
def test_watch_settings_take_their_range_edges(key: str, value: int) -> None:
    found = parse(f"\n[limits.watch]\n{key} = {value}\n").limits.watch
    assert getattr(found, key) == value


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        ("not_listening_grace_minutes", 0, "1 to 1440"),
        ("not_listening_grace_minutes", 1441, "1 to 1440"),
        ("join_within_minutes", 0, "1 to 120"),
        ("join_within_minutes", 121, "1 to 120"),
        ("auto_restarts", -1, "0 to 3"),
        ("auto_restarts", 4, "0 to 3"),
        ("retry_window_minutes", 9, "10 to 1440"),
        ("retry_window_minutes", 1441, "10 to 1440"),
    ],
)
def test_watch_settings_refuse_values_out_of_range(key: str, value: int, reason: str) -> None:
    assert problems(f"\n[limits.watch]\n{key} = {value}\n") == [f"limits.watch.{key}: {reason}"]


@pytest.mark.parametrize("value", ["true", "1.5", '"15"'])
def test_watch_settings_are_integers(value: str) -> None:
    assert problems(f"\n[limits.watch]\nauto_restarts = {value}\n") == [
        "limits.watch.auto_restarts: expected an integer"
    ]


def test_watch_settings_refuse_an_unknown_key() -> None:
    assert problems("\n[limits.watch]\ngrace_minutes = 5\n") == [
        "limits.watch.grace_minutes: unknown key"
    ]


def test_the_diagnostic_is_on_for_every_placement_by_default() -> None:
    found = parse().limits.watch
    assert (found.diagnose, found.diagnose_agents) == (True, ())


def test_the_diagnostic_takes_its_switch_and_agents() -> None:
    found = parse(
        '\n[limits.watch]\ndiagnose = false\ndiagnose_agents = ["review-codex-1", "rv"]\n'
    ).limits.watch
    assert (found.diagnose, found.diagnose_agents) == (False, ("review-codex-1", "rv"))


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ('["Review"]', "each entry must be an agent's handle (2 to 31 of a-z, 0-9 and -)"),
        ('["r"]', "each entry must be an agent's handle (2 to 31 of a-z, 0-9 and -)"),
        ("[1]", "each entry must be an agent's handle (2 to 31 of a-z, 0-9 and -)"),
        ('["rv", "rv"]', "names a handle twice"),
    ],
)
def test_diagnose_agents_refuses_what_is_no_handle(value: str, reason: str) -> None:
    assert problems(f"\n[limits.watch]\ndiagnose_agents = {value}\n") == [
        f"limits.watch.diagnose_agents: {reason}"
    ]


def test_diagnose_is_true_or_false() -> None:
    assert problems("\n[limits.watch]\ndiagnose = 1\n") == [
        "limits.watch.diagnose: expected true or false"
    ]


# --- timestamps ------------------------------------------------------------------------------


def test_stamp_is_the_wire_form() -> None:
    assert watch.stamp(0) == "1970-01-01T00:00:00Z"
    assert watch.stamp(59.9) == "1970-01-01T00:00:59Z"
    assert watch.WIRE_TIMESTAMP.fullmatch(watch.stamp(T0))


@pytest.mark.parametrize(
    "value",
    [
        "2026-11-20T20:26:00+00:00",
        "2026-11-20T20:26:00.5Z",
        "2026-11-20 20:26:00Z",
        "2026-13-01T00:00:00Z",
        "1800000000",
        1800000000,
        None,
    ],
)
def test_parse_stamp_takes_the_wire_form_only(value: object) -> None:
    assert watch.parse_stamp(value) is None


def test_parse_stamp_round_trips() -> None:
    assert watch.parse_stamp(watch.stamp(T0)) == T0


def test_offset_from_server_time() -> None:
    assert watch.offset_from(watch.stamp(T0), T0 - 90) == 90
    assert watch.offset_from("soon", T0) is None


# --- session facts and triggers --------------------------------------------------------------


def session(**fields: object) -> dict[str, object]:
    base: dict[str, object] = {
        "started_at": None, "not_listening_since": None, "paused": False, "dormant": False,
    }  # fmt: skip
    return {"id": "plc-0003", "session": {**base, **fields}}


def test_session_facts_read_the_hubs_object() -> None:
    facts = watch.session_facts(session(started_at=watch.stamp(T0), paused=True))
    assert facts == watch.SessionFacts(T0, None, True, False)
    assert facts is not None and facts.resting


def test_session_null_or_absent_or_malformed_gives_no_facts() -> None:
    assert watch.session_facts({"session": None}) is None
    assert watch.session_facts({}) is None
    assert watch.session_facts(session(paused="no")) is None
    assert watch.session_facts(session(started_at="2026-11-20T20:26:00+00:00")) is None


def test_takes_finding_reads_the_keys_presence() -> None:
    assert watch.takes_finding({"session": None})
    assert not watch.takes_finding({})


def facts(
    started: float | None = None, quiet: float | None = None, paused: bool = False,
    dormant: bool = False,
) -> watch.SessionFacts:  # fmt: skip
    return watch.SessionFacts(started, quiet, paused, dormant)


def when(
    found: watch.SessionFacts | None, now: float, run: float | None = T0, interactive: bool = True
) -> str | None:
    return watch.trigger(
        found, interactive=interactive, run_started=run, hub_now=now, grace=15 * MIN,
        join_within=10 * MIN,
    )  # fmt: skip


def test_not_listening_past_the_grace() -> None:
    joined = facts(started=T0 + MIN, quiet=T0 + 20 * MIN)
    assert when(joined, T0 + 35 * MIN - 1) is None
    assert when(joined, T0 + 35 * MIN) == watch.NOT_LISTENING


def test_not_listening_counts_the_grace_from_this_runs_start() -> None:
    # The hub still reports the episode of the session before the restart.
    stale = facts(started=T0 + MIN, quiet=T0 - 60 * MIN)
    assert when(stale, T0 + 15 * MIN - 1) is None
    assert when(stale, T0 + 15 * MIN) == watch.NOT_LISTENING


def test_not_listening_on_an_adopted_session_counts_from_the_episode() -> None:
    assert when(facts(started=T0 - 99 * MIN, quiet=T0), T0 + 15 * MIN, run=None) == (
        watch.NOT_LISTENING
    )


def test_supervised_sessions_are_never_not_listening() -> None:
    joined = facts(started=T0 + MIN, quiet=T0 + MIN)
    assert when(joined, T0 + 99 * MIN, interactive=False) is None


def test_never_joined_after_join_within() -> None:
    assert when(facts(), T0 + 10 * MIN - 1) is None
    assert when(facts(), T0 + 10 * MIN) == watch.NEVER_JOINED
    assert when(facts(started=T0 - MIN), T0 + 10 * MIN) == watch.NEVER_JOINED  # an earlier one
    assert when(facts(started=T0 + MIN), T0 + 99 * MIN) is None


def test_never_joined_needs_a_known_start() -> None:
    assert when(facts(), T0 + 99 * MIN, run=None) is None


def test_never_joined_goes_first_when_both_hold() -> None:
    assert when(facts(started=T0 - 99 * MIN, quiet=T0 - 99 * MIN), T0 + 99 * MIN) == (
        watch.NEVER_JOINED
    )


@pytest.mark.parametrize("rest", [{"paused": True}, {"dormant": True}])
def test_resting_agents_have_no_trigger(rest: dict[str, bool]) -> None:
    assert when(facts(quiet=T0, **rest), T0 + 99 * MIN) is None
    assert when(facts(**rest), T0 + 99 * MIN) is None


def test_a_foreign_placement_has_no_trigger() -> None:
    assert when(None, T0 + 99 * MIN) is None


def test_the_grace_counts_from_watched_since_and_never_joined_keeps_to_the_run() -> None:
    # Adopted after the runner's own restart at T0: its start unknown, quiet for an hour.
    adopted = facts(quiet=T0 - 60 * MIN)

    def at(now: float) -> str | None:
        return watch.trigger(
            adopted, interactive=True, run_started=None, hub_now=now, grace=15 * MIN,
            join_within=10 * MIN, watched_since=T0,
        )  # fmt: skip

    assert at(T0) is None
    assert at(T0 + 15 * MIN - 1) is None
    assert at(T0 + 15 * MIN) == watch.NOT_LISTENING
    # No session started at all, yet no never_joined: the run's start is unknown.
    assert at(T0 + 99 * MIN) == watch.NOT_LISTENING
    assert watch.trigger(
        facts(), interactive=False, run_started=None, hub_now=T0 + 99 * MIN, grace=15 * MIN,
        join_within=10 * MIN, watched_since=T0,
    ) is None  # fmt: skip


def test_a_session_started_in_the_runs_second_counts_as_joined() -> None:
    # The hub's times have whole seconds: a session at T0 joined a run started at T0 + 0.6.
    def joined(started: float) -> str | None:
        return watch.trigger(
            facts(started=started), interactive=False, run_started=T0 + 0.6,
            hub_now=T0 + 99 * MIN, grace=15 * MIN, join_within=10 * MIN,
        )  # fmt: skip

    assert joined(T0) is None
    assert joined(T0 - 1) == watch.NEVER_JOINED


# --- the login probe (keeper.login_state, security review A1942) ----------------------------


class Probe:
    """A stand-in for AsUser.run: the probe's answer, or the exception it raises."""

    def __init__(
        self, code: int = 0, out: str = "", err: str = "", raises: Any = None,
        direct: bool = True,
    ) -> None:  # fmt: skip
        self.done = subprocess.CompletedProcess(["probe"], code, out, err)
        self.raises = raises
        self.direct = direct  # AsUser.direct: the runner's own user here
        self.env: Any = "not run"

    def run(
        self, argv: list[str], env: Any = None, **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        self.env = env
        if self.raises is not None:
            raise self.raises
        return self.done


def login(harness: str, probe: Probe, binary: str | None = "/bin/tool") -> str:
    return keeper.login_state(harness, binary, probe)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("harness", "probe", "answer"),
    [
        ("claude-code", Probe(0), "ok"),
        # A logout and an error answer alike (ops' live check, keeper.LOGIN_NEEDED).
        ("claude-code", Probe(1), "unknown"),
        ("claude-code", Probe(1, out="Not logged in\n"), "unknown"),
        ("claude-code", Probe(2), "unknown"),
        ("claude-code", Probe(127), "unknown"),
        ("claude-code", Probe(126), "unknown"),
        ("claude-code", Probe(255), "unknown"),  # ssh could not reach the host
        ("claude-code", Probe(-9), "unknown"),  # killed by a signal
        ("codex", Probe(255, err="Not logged in\n"), "unknown"),
        ("codex", Probe(-9), "unknown"),
        ("claude-code", Probe(raises=subprocess.TimeoutExpired("claude", 30)), "unknown"),
        ("claude-code", Probe(raises=OSError("no such binary")), "unknown"),
        ("codex", Probe(0, out="Logged in using ChatGPT\n"), "ok"),
        ("codex", Probe(1, err="Not logged in\n"), "needed"),  # its documented answer
        ("codex", Probe(1, err="Error checking login status: disk full\n"), "unknown"),
        ("codex", Probe(1), "unknown"),
        ("codex", Probe(2, err="Not logged in\n"), "unknown"),
        ("codex", Probe(raises=subprocess.TimeoutExpired("codex", 30)), "unknown"),
        ("opencode", Probe(1), "unknown"),  # no probe
        ("antigravity", Probe(1), "unknown"),
    ],
)
def test_only_the_documented_answer_is_a_needed_login(
    harness: str, probe: Probe, answer: str
) -> None:
    assert login(harness, probe) == answer


def test_no_binary_is_an_unknown_login() -> None:
    assert login("codex", Probe(1, err="Not logged in\n"), binary=None) == "unknown"


def test_the_probe_runs_with_the_agents_path_through_sudo_or_ssh() -> None:
    path = "/usr/local/bin:/usr/bin:/bin"
    remote = Probe(0, direct=False)
    found = keeper.login_state("claude-code", "/bin/c", remote, path)  # type: ignore[arg-type]
    assert found == "ok" and remote.env == {"PATH": path}
    here = Probe(0)
    found = keeper.login_state("claude-code", "/bin/c", here, path)  # type: ignore[arg-type]
    assert found == "ok" and here.env is None  # the runner's own environment, as before


# --- signals and the diagnosis ---------------------------------------------------------------


def sig(**fields: object) -> dict[str, object]:
    base: dict[str, object] = {
        "process": "alive", "exit_code": None, "below": "idle", "pane_match": [],
        "login": "ok", "pickup_code": None,
    }  # fmt: skip
    return watch.signals(**{**base, **fields})  # type: ignore[arg-type]


def test_signals_carry_every_key() -> None:
    assert tuple(sig()) == (
        "process", "exit_code", "below", "pane_match", "login", "pickup_code",
    )  # fmt: skip


def test_signals_of_a_gone_process_have_nothing_below_and_an_alive_one_no_exit_code() -> None:
    assert sig(process="gone", exit_code=1, below="waiting")["below"] == "unknown"
    assert sig(process="gone", exit_code=1)["exit_code"] == 1
    assert sig(process="alive", exit_code=1)["exit_code"] is None


@pytest.mark.parametrize(
    "bad",
    [
        {"process": "dead"},
        {"below": "busy"},
        {"login": "expired"},
        {"exit_code": True},
        {"exit_code": 2**31},
        {"pane_match": ["usage_limit", "usage_limit"]},
        {"pane_match": ["screen_text"]},
        {"pickup_code": "Not A Code"},
        {"pickup_code": "forbidden\n"},
    ],
)
def test_signals_refuse_what_the_hub_refuses(bad: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        sig(**bad)


def cause(
    trigger: str, found: dict[str, object], limit: bool = False, quiet: float | None = 0.0
) -> str | None:
    return watch.diagnose(
        trigger, found, limit_exit=limit, quiet_for=quiet, tool_call_max=120 * MIN
    )


def test_login_goes_first() -> None:
    found = sig(login="needed", process="gone", exit_code=22)
    assert cause(watch.NOT_LISTENING, found, limit=True) == "login_invalid"


def test_usage_limit_before_an_exit() -> None:
    assert cause(watch.NEVER_JOINED, sig(process="gone", exit_code=22), limit=True) == (
        "usage_limit"
    )


def test_harness_exited() -> None:
    assert cause(watch.NOT_LISTENING, sig(process="gone", exit_code=1)) == "harness_exited"
    assert cause(watch.NEVER_JOINED, sig(process="gone", exit_code=0)) == "harness_exited"


def test_not_listening_by_what_runs_below() -> None:
    assert cause(watch.NOT_LISTENING, sig(below="waiting")) == "wait_deaf"
    assert cause(watch.NOT_LISTENING, sig(below="idle")) == "not_waiting"
    assert cause(watch.NOT_LISTENING, sig(below="unknown")) == "unknown"


def test_work_below_is_looked_at_again_until_tool_call_max() -> None:
    working = sig(below="working")
    assert cause(watch.NOT_LISTENING, working, quiet=120 * MIN - 1) is None
    assert cause(watch.NOT_LISTENING, working, quiet=120 * MIN) == "unknown"


def test_never_joined_whatever_runs_below() -> None:
    for below in ("waiting", "working", "idle", "unknown"):
        assert cause(watch.NEVER_JOINED, sig(below=below)) == "never_joined"


def test_a_pane_match_decides_nothing_alone() -> None:
    found = sig(below="idle", pane_match=["usage_limit", "login_prompt"])
    assert cause(watch.NOT_LISTENING, found) == "not_waiting"


def test_no_login_probe_lets_the_diagnosis_go_on() -> None:
    found = sig(login="unknown", below="waiting", pane_match=["login_prompt"])
    assert cause(watch.NOT_LISTENING, found) == "wait_deaf"


# --- the finding -----------------------------------------------------------------------------


def test_finding_has_the_contracts_shape() -> None:
    built = watch.finding("wait_deaf", T0, sig(below="waiting"))
    assert set(built) == {"cause", "seen_at", "signals"}
    assert built["seen_at"] == watch.stamp(T0)
    assert built["signals"]["below"] == "waiting"


def test_finding_carries_its_log_when_there_is_one() -> None:
    log = [{"at": watch.stamp(T0), "line": "plc-0003: started"}]
    assert watch.finding("unknown", T0, sig(), log)["log"] == log


def test_finding_refuses_an_unknown_cause() -> None:
    with pytest.raises(ValueError):
        watch.finding("tired", T0, sig())


def test_the_lists_are_the_hubs() -> None:
    assert watch.CAUSES == (
        "harness_exited", "not_waiting", "wait_deaf", "never_joined", "usage_limit",
        "login_invalid", "pickup_refused", "unknown",
    )  # fmt: skip
    assert watch.PANE_CODES == ("usage_limit", "login_prompt", "question_prompt")
    restarting = {"harness_exited", "wait_deaf", "never_joined", "unknown"}
    assert set(watch.RESTART_CAUSES) == restarting


# --- the pane's signatures -------------------------------------------------------------------


# Codex 0.172.0 waiting at its sign-in onboarding, as `tmux capture-pane -p` showed it on a host
# (ops, 2026-12-01, tsk-c1jqteyv1wza): the screen the one verified signature is read from. Kept
# as quoted lines, so this file shown in a pane is not that screen itself.
CODEX_0172_SIGNIN = "\n".join([
    "  Welcome to Codex, OpenAI's command-line coding agent",
    "",
    "  Choose how you want to use Codex.",
    "",
    "> 1. Sign in with ChatGPT",
    "     Usage included with Plus, Pro, Business, and Enterprise plans",
    "",
    "  2. Sign in with Device Code",
    "     Sign in from another device with a one-time code",
    "",
    "  3. Sign in another way",
    "     Use an API key or another provider",
    "",
    "  Press enter to continue",
    "",
])  # fmt: skip
RUNNER_SRC = Path(watch.__file__).parent


def pane(screen: str, tmp_path: Path) -> tmux.Tmux:
    """A Tmux whose pane shows `screen`, read through the real `pane_lines`."""

    def run(argv: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(list(argv), 0, screen, "")

    return tmux.Tmux(tmp_path / "s", tmp_path / "c", "/h", "/bin", tmp_path, run=run)


def codes_on(screen: str, tmp_path: Path, version: str | None = "0.172.0") -> list[str]:
    lines = watch.pane_texts("codex", version)
    return watch.pane_match("codex", version, pane(screen, tmp_path).pane_lines("s_1", lines))


def test_the_verified_signatures_are_codex_0172_sign_in_only() -> None:
    assert watch.PANE_SIGNATURES == (
        watch.PaneSignature(
            "codex", ("0.172.0",), "login_prompt",
            ("Choose how you want to use Codex.", "Use an API key or another provider",
             "Press enter to continue"),
        ),
    )  # fmt: skip
    assert watch.pane_texts("claude-code", "2.1.300") == ()
    assert watch.pane_match("claude-code", "2.1.300", {"anything"}) == []


def test_codex_0172_sign_in_screen_reads_as_login_prompt(tmp_path: Path) -> None:
    """The captured screen, through the real matcher: only the pinned version a run verified
    matches. The cursor on another option changes nothing the signature reads."""
    assert codes_on(CODEX_0172_SIGNIN, tmp_path) == ["login_prompt"]
    # Exactly the verified version: a later patch, a prerelease or a shorter form is another one
    # (A3054: a prefix-matching gate passed the tests without these).
    for other in ("0.171.0", "0.172.1", "0.172.0-alpha.1", "0.172", "0.172.0+build", None):
        assert codes_on(CODEX_0172_SIGNIN, tmp_path, other) == [], other
    moved = CODEX_0172_SIGNIN.replace("> 1.", "  1.").replace("  2.", "> 2.")
    assert codes_on(moved, tmp_path) == ["login_prompt"]


def test_the_signature_words_in_source_or_a_diff_are_no_sign_in_screen(tmp_path: Path) -> None:
    """Review A3053: an agent reading the code that holds the signature, or this test, or a diff
    of either, shows the same words, but never as lines of their own, and never all of them."""
    for source in (RUNNER_SRC / "watch.py", Path(__file__)):
        text = source.read_text(encoding="utf-8")
        assert codes_on(text, tmp_path) == [], source
        diff = "\n".join("+" + line for line in text.splitlines())
        assert codes_on(diff, tmp_path) == [], source
        numbered = "\n".join(f"{n:>5}  {line}" for n, line in enumerate(text.splitlines(), 1))
        assert codes_on(numbered, tmp_path) == [], source
    # One line of the menu alone, as a page or a log line could show it, is not the menu.
    assert codes_on("  Choose how you want to use Codex.\n", tmp_path) == []
    assert codes_on("codex is thinking\n> run the tests\n", tmp_path) == []


def test_a_signature_matches_only_its_harness_and_versions() -> None:
    known = (
        watch.PaneSignature("codex", ("0.169.0",), "login_prompt", ("Sign in", "Pick one")),
        watch.PaneSignature("codex", ("0.169.0",), "usage_limit", ("limit reached",)),
    )
    assert watch.pane_texts("codex", "0.169.0", known) == ("Sign in", "Pick one", "limit reached")
    shown = {"limit reached", "Sign in", "Pick one"}
    assert watch.pane_match("codex", "0.169.0", shown, known) == ["usage_limit", "login_prompt"]
    # Every line of a signature, not one of them.
    assert watch.pane_match("codex", "0.169.0", {"Sign in"}, known) == []
    assert watch.pane_match("codex", "0.170.0", shown, known) == []
    assert watch.pane_match("codex", None, shown, known) == []
    assert watch.pane_match("claude-code", "0.169.0", shown, known) == []
    assert watch.pane_match("codex", "0.169.0", None, known) == []


# --- the cap ---------------------------------------------------------------------------------


def test_the_cap_allows_auto_restarts_within_the_window() -> None:
    window = 120 * MIN
    assert watch.may_restart([], T0, window, 1) == (True, [])
    assert watch.may_restart([T0 - MIN], T0, window, 1) == (False, [T0 - MIN])
    assert watch.may_restart([T0 - window], T0, window, 1) == (True, [])
    assert watch.may_restart([T0 - MIN], T0, window, 2) == (True, [T0 - MIN])
    assert watch.may_restart([], T0, window, 0) == (False, [])


def test_hung_report() -> None:
    exited = watch.hung_report(watch.NOT_LISTENING, held=False)
    assert exited == ("exited", "hung", "not_listening")
    held = watch.hung_report(watch.NEVER_JOINED, held=True)
    assert held == ("failed", "hung", "never_joined")


# --- the notes -------------------------------------------------------------------------------


def test_notes_keep_each_placements_lines_with_its_id() -> None:
    notes = watch.Notes()
    assert notes.add("plc-0003", T0, "started claude-code") == "plc-0003: started claude-code"
    notes.add("plc-0004", T0, "started codex")
    assert notes.entries("plc-0003") == [(T0, "plc-0003: started claude-code")]
    notes.forget("plc-0003")
    assert notes.entries("plc-0003") == []
    assert len(notes.entries("plc-0004")) == 1


def test_notes_keep_the_newest_lines() -> None:
    notes = watch.Notes()
    for n in range(watch.LOG_LINES_MAX + 5):
        notes.add("plc-0003", T0 + n, f"line {n}")
    kept = notes.entries("plc-0003")
    assert len(kept) == watch.LOG_LINES_MAX
    assert kept[0][1] == "plc-0003: line 5"


# --- the scrub -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "secret",
    [
        "ghp_abcDEF0123456789abcdef0123456789abcd",
        "gho_abcDEF0123456789",
        "ghu_abcDEF0123456789",
        "ghs_abcDEF0123456789",
        "ghr_abcDEF0123456789",
        "github_pat_11ABCDEFG0_abcdefghijklmnopqrstuvwxyz",
        "glpat-abcDEF0123456789xyz",
        "sk-ant-api03-abcDEF_0123456789-xyz",
        "sk-proj-abcDEF0123456789",
        "sk-abcDEF0123456789",
        "xai-abcDEF0123456789",
        "AIzaSyA1234567890abcdefghijklmnopqrstu",
        "ya29.a0AfH6SMBabcdef",
        "AKIAIOSFODNN7EXAMPLE",
        "ASIAIOSFODNN7EXAMPLE",
        "xoxa-123-456-abc",
        "xoxb-123456789012-abcDEF",
        "xoxp-1-2-3-abc",
        "xoxr-abc",
        "xoxs-abc-def",
        "sk_live_51HabcdefGHIJKLMNOP",
        "sk_test_abcdefghijklmnop12",
        "rk_live_abcdefghijklmnop12",
        "rk_test_abcdefghijklmnop12",
        "hf_abcdefghijklmnopqrstuvwxyz12",
        "npm_abcdefghijklmnopqrstuvwxyz1234",
    ],
)
def test_scrub_replaces_each_kind_of_secret(secret: str) -> None:
    assert watch.scrub(f"plc-0003: token {secret} seen") == "plc-0003: token <secret> seen"
    assert watch.scrub(f"plc-0003: key={secret}") == "plc-0003: key=<secret>"


@pytest.mark.parametrize(
    ("line", "scrubbed"),
    [
        ("plc-0003: clone https://bob:hunter2@github.com/o/r failed",
         "plc-0003: clone https://<secret>@github.com/o/r failed"),
        ("plc-0003: clone https://x-access-token:ghs_abc@github.com/o/r",
         "plc-0003: clone https://<secret>@github.com/o/r"),
        ("plc-0003: push to https://abc123token@gitlab.example/o/r",
         "plc-0003: push to https://<secret>@gitlab.example/o/r"),
        ("plc-0003: ssh://git@github.com:22/o/r", "plc-0003: ssh://<secret>@github.com:22/o/r"),
    ],
)  # fmt: skip
def test_scrub_replaces_a_urls_userinfo_and_keeps_scheme_and_host(line: str, scrubbed: str) -> None:
    assert watch.scrub(line) == scrubbed


@pytest.mark.parametrize(
    "line",
    [
        "plc-0003: tsk_live_abcdefghijklmnopqrstuv",
        "plc-0003: ask_live_abcdefghijklmnopqrstuv",
        "plc-0003: hf_hub_download and npm_install_x",
        "plc-0003: my_npm_abcdefghijklmnopqrstuvwxyz",
        "plc-0003: sk_live_short",
        "plc-0003: https://hub.example/x and mail me@example.org",
    ],
)
def test_scrub_leaves_underscore_names_and_plain_urls_alone(line: str) -> None:
    assert watch.scrub(line) == line


def test_scrub_replaces_an_authorization_value() -> None:
    assert watch.scrub("plc-0003: Authorization: Bearer abc.DEF-123") == (
        "plc-0003: Authorization: <secret>"
    )
    plain = watch.scrub("plc-0003: authorization=token abc123")
    assert plain == "plc-0003: authorization=<secret>"
    assert watch.scrub("plc-0003: AUTHORIZATION: abc123, next") == (
        "plc-0003: AUTHORIZATION: <secret>, next"
    )


@pytest.mark.parametrize(
    ("line", "scrubbed"),
    [
        ("plc-0003: authorization='abc123'", "plc-0003: authorization='<secret>'"),
        ('plc-0003: {"Authorization": "Bearer abc.DEF"}',
         'plc-0003: {"Authorization": "<secret>"}'),
        ("plc-0003: headers {'authorization': 'token abc'}",
         "plc-0003: headers {'authorization': '<secret>'}"),
    ],
)  # fmt: skip
def test_scrub_replaces_a_quoted_authorization_value(line: str, scrubbed: str) -> None:
    assert watch.scrub(line) == scrubbed


def test_scrub_replaces_a_bearer_token_anywhere() -> None:
    assert watch.scrub("plc-0003: sent Bearer abc.DEF/123+= then") == (
        "plc-0003: sent Bearer <secret> then"
    )
    assert watch.scrub("plc-0003: bearer xyz") == "plc-0003: bearer <secret>"


@pytest.mark.parametrize(
    ("line", "scrubbed"),
    [
        ("plc-0003: cwd /home/alice/repo done", "plc-0003: cwd <path> done"),
        ("plc-0003: cwd /Users/bob/repo done", "plc-0003: cwd <path> done"),
        ("plc-0003: cwd C:\\Users\\carol\\repo done", "plc-0003: cwd <path> done"),
        ("plc-0003: cwd C:/Users/dave/repo done", "plc-0003: cwd <path> done"),
        ("plc-0003: cwd c:\\users\\erin done", "plc-0003: cwd <path> done"),
        ("plc-0003: cwd C:\\USERS\\frank\\repo done", "plc-0003: cwd <path> done"),
        ("plc-0003: cwd c:/users/gina done", "plc-0003: cwd <path> done"),
        ("plc-0003: cwd /USERS/hal/repo done", "plc-0003: cwd <path> done"),
        ("plc-0003: cwd /root/.config done", "plc-0003: cwd <path> done"),
        ("plc-0003: cwd /root done", "plc-0003: cwd <path> done"),
        ("plc-0003: HOME=/home/alice", "plc-0003: HOME=<path>"),
        ("plc-0003: in '/home/alice/x'", "plc-0003: in '<path>'"),
        ("plc-0003: at /srv/data/home/alice/x", "plc-0003: at <path>"),
    ],
)
def test_scrub_replaces_paths_that_hold_a_user_name(line: str, scrubbed: str) -> None:
    assert watch.scrub(line) == scrubbed


@pytest.mark.parametrize(
    "line",
    [
        "plc-0003: card tsk-twmms66p1ww4 done",
        "plc-0003: task-abcdefgh",
        "plc-0003: risk-free",
        "plc-0003: running as root",
        "plc-0003: /rooted/x and /srv/state/x and /home/",
        "plc-0003: exited 1 (generation 4, restart 2)",
        "plc-0003: x_ghp_abcdef0123 and AKIA1234",
        "plc-0003: <path> and <secret> stay",
        "plc-0003: not listening since 20:09Z, a maity wait runs: restart, resuming",
    ],
)
def test_scrub_leaves_runner_text_alone(line: str) -> None:
    assert watch.scrub(line) == line


# --- finding.log -----------------------------------------------------------------------------


def entries(*lines: str, at: float = T0) -> list[tuple[float, str]]:
    return [(at + n, line) for n, line in enumerate(lines)]


def test_log_takes_only_this_placements_lines() -> None:
    got = watch.log_entries(
        "plc-1",
        entries("plc-1: started", "plc-10: started", "plc-2: started", "supervisor: x",
                "plc-1 without the colon", "plc-1: exited 1"),
    )  # fmt: skip
    assert [e["line"] for e in got] == ["plc-1: started", "plc-1: exited 1"]


def test_log_times_are_hub_time_in_the_wire_form() -> None:
    got = watch.log_entries("plc-1", [(T0, "plc-1: started")], offset=90)
    assert got == [{"at": watch.stamp(T0 + 90), "line": "plc-1: started"}]


def test_log_drops_a_line_in_the_hubs_credential_format() -> None:
    got = watch.log_entries("plc-1", entries("plc-1: mty1.cred0123.secretPART_x-y", "plc-1: kept"))
    assert [e["line"] for e in got] == ["plc-1: kept"]


def test_log_scrubs_before_it_writes_ascii() -> None:
    # A tab is still a space to the scrub, and a non-ASCII character does not split a token.
    got = watch.log_entries(
        "plc-1",
        entries("plc-1: Authorization:\tBearer abc123", "plc-1: token ghp_abcédef123 seen",
                "plc-1: sent Bearer abcédef\tdone"),
    )  # fmt: skip
    lines = [entry["line"] for entry in got]
    assert lines == [
        "plc-1: Authorization:?<secret>",
        "plc-1: token <secret> seen",
        "plc-1: sent Bearer <secret>?done",
    ]
    assert not any("abc" in line or "def" in line for line in lines)


def test_log_scrubs_each_line() -> None:
    got = watch.log_entries("plc-1", entries("plc-1: token ghp_abcdef012345 at /home/alice/x"))
    assert got[0]["line"] == "plc-1: token <secret> at <path>"


def test_log_writes_printable_ascii() -> None:
    got = watch.log_entries("plc-1", entries("plc-1: caf\u00e9\tok\n"))
    assert got[0]["line"] == "plc-1: caf??ok?"


def test_log_cuts_a_long_line() -> None:
    exact = "plc-1: " + "a" * (watch.LOG_LINE_BYTES - len("plc-1: "))
    longer = exact + "b"
    got = watch.log_entries("plc-1", entries(exact, longer))
    assert got[0]["line"] == exact
    assert len(got[1]["line"]) == watch.LOG_LINE_BYTES
    assert got[1]["line"] == longer[: watch.CUT_AT] + "..."


def test_log_scrubs_before_it_cuts() -> None:
    secret = "ghp_" + "x" * 40
    line = "plc-1: " + "a" * 1010 + " " + secret  # the secret straddles the cut
    got = watch.log_entries("plc-1", entries(line))
    assert "ghp_" not in got[0]["line"]
    assert got[0]["line"].endswith("...")


def test_log_scrubs_a_runaway_line() -> None:
    line = "plc-1: ghp_abcdef012345 " + "a" * 10_000
    got = watch.log_entries("plc-1", entries(line))
    assert got[0]["line"].startswith("plc-1: <secret> aaa")
    assert len(got[0]["line"]) == watch.LOG_LINE_BYTES


def test_log_keeps_the_newest_200_lines() -> None:
    lines = [f"plc-1: line {n}" for n in range(watch.LOG_LINES_MAX + 1)]
    got = watch.log_entries("plc-1", entries(*lines))
    assert len(got) == watch.LOG_LINES_MAX
    assert got[0]["line"] == "plc-1: line 1"
    assert got[-1]["line"] == f"plc-1: line {watch.LOG_LINES_MAX}"


def test_log_keeps_within_24_kib() -> None:
    line = "plc-1: " + "a" * (1000 - len("plc-1: "))  # 1000 bytes
    got = watch.log_entries("plc-1", entries(*[line] * 30))
    assert len(got) == 24  # 24 000 bytes; 25 would pass 24 576
    assert sum(len(e["line"]) for e in got) <= watch.LOG_TOTAL_BYTES
    assert got[-1]["at"] == watch.stamp(T0 + 29)  # the newest kept


def test_log_lines_meet_the_hubs_bounds() -> None:
    wide = "\u00fc" * 2000
    got = watch.log_entries("plc-1", entries(*[f"plc-1: {wide} {n}" for n in range(300)]))
    assert len(got) <= watch.LOG_LINES_MAX
    assert sum(len(e["line"]) for e in got) <= watch.LOG_TOTAL_BYTES
    for entry in got:
        assert 1 <= len(entry["line"].encode("ascii")) <= watch.LOG_LINE_BYTES
        assert watch.WIRE_TIMESTAMP.fullmatch(entry["at"])


# --- the diagnostic (cli/context/runner.md, "The watch reports a diagnostic") -----------------

PS = """\
  100     1 tmux new-session
  200   100 /opt/codex/bin/codex -C /home/alice/ws/clone -m gpt-5 a-very-long-prompt-word
  300   200 /usr/bin/bash -c npm test --token=ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123 extra more
  310   300 node /home/alice/ws/clone/node_modules/.bin/jest
  400   200 /usr/bin/sleep 600
  500     1 unrelated
"""


def test_the_tree_shows_the_harness_and_its_descendants_only() -> None:
    assert tmux.tree(PS, 200, 30, 4, 60) == [
        "codex -C <path> -m gpt-5 (+1 words)",
        "  bash -c npm test --token=<secret> (+2 words)",
        "    node <path>",
        "  sleep 600",
    ]
    assert tmux.tree(PS, 200, 30, watch.DIAG_TREE_WORDS, 60)[:2] == [
        "codex -C <path> (+3 words)",
        "  bash -c npm (+4 words)",
    ]


def test_the_tree_is_capped_and_cuts_long_words() -> None:
    got = tmux.tree(PS, 200, 2, 1, 8)
    assert got == ["codex -C (+4 words)", "(+3 more processes)"]
    assert tmux.tree(PS, 200, 30, 1, 8)[1] == "  bash -c (+5 words)"
    assert tmux.tree(PS, 200, 30, 5, 8)[0] == "codex -C <path> -m gpt-5 a-ver..."


def test_the_pane_tail_drops_trailing_empty_lines_and_keeps_the_last(tmp_path: Path) -> None:
    backend = pane("a\nb\nc\n\n   \n", tmp_path)
    assert backend.pane_tail("s_1", 2) == ["b", "c"]
    assert backend.pane_tail("s_1", 40) == ["a", "b", "c"]


def test_the_process_tree_reads_ps_below_the_panes_process(tmp_path: Path) -> None:
    backend = pane(PS, tmp_path)
    session = tmux.Session("s_1", False, None, 200, "plc-0003", 1)
    assert backend.process_tree(session, 30, 4, 60) == tmux.tree(PS, 200, 30, 4, 60)
    assert backend.process_tree(tmux.Session("s_1", False, None, None, None, 1), 30, 4, 60) is None


def test_the_diagnostic_scrubs_the_tree_and_the_pane() -> None:
    lines = watch.diagnostic(
        "plc-0003", 1_800_000_000.0, headline="not listening since 08:02Z",
        watch_state="0 of 1 restart(s)", activity="interactive",
        tree=tmux.tree(PS, 200, 30, 4, 60),
        pane=["› Working (12m 03s)", "export GH_TOKEN=ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123",
              "x" * 500],
    )  # fmt: skip
    text = [line for _, line in lines]
    assert text[:4] == [
        "plc-0003: diagnostic: not listening since 08:02Z",
        "plc-0003: diagnostic: watch: 0 of 1 restart(s)",
        "plc-0003: diagnostic: activity: interactive",
        "plc-0003: diagnostic: process tree, 4 lines:",
    ]
    joined = "\n".join(text)
    assert "ghp_" not in joined and "alice" not in joined
    assert "plc-0003: diagnostic tree:   bash -c npm test --token=<secret> (+2 words)" in text
    assert "plc-0003: diagnostic pane: ? Working (12m 03s)" in text
    assert "plc-0003: diagnostic pane: export GH_TOKEN=<withheld>" in text
    assert f"plc-0003: diagnostic pane: {'x' * 197}..." in text
    # Every line reaches the finding's log, whole, and every one is printable ASCII.
    sent = watch.log_entries("plc-0003", lines)
    assert [e["line"] for e in sent] == text


def test_the_diagnostic_keeps_the_last_pane_lines_and_says_what_it_could_not_read() -> None:
    pane = [f"line {n}" for n in range(100)]
    text = [line for _, line in watch.diagnostic(
        "plc-0003", 0.0, headline="h", watch_state="w", activity="a", tree=None, pane=pane,
    )]  # fmt: skip
    assert "plc-0003: diagnostic: process tree: unreadable" in text
    assert f"plc-0003: diagnostic: pane, last {watch.DIAG_PANE_LINES} lines:" in text
    assert text[-1] == "plc-0003: diagnostic pane: line 99"
    assert "plc-0003: diagnostic pane: line 59" not in text
    assert "plc-0003: diagnostic pane: line 60" in text
    none = [line for _, line in watch.diagnostic(
        "plc-0003", 0.0, headline="h", watch_state="w", activity="a", tree=[], pane=None,
    )]  # fmt: skip
    assert none[-1] == "plc-0003: diagnostic: pane: unreadable"


# Secrets that sat past the 60th character of an argument word, so the first version cut them
# before the scrub saw the whole word (maity-review-agy-007's review of #2847, P1-1): a URL's
# userinfo whose `@` the cut removed, and length-gated keys left shorter than their gate.
HEX64 = "0123456789abcdef" * 4
GH_PASS = "supersecret" + "0123456789abcdefghijklmnopqrst"
HF_BODY = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcd"
AK_BODY = "ABCDEFGHIJKLMNOP"
LEAKS = f"""\
  100     1 tmux new-session
  200   100 /opt/codex/bin/codex resume
  300   200 /usr/bin/psql postgresql://maity:{HEX64}@127.0.0.1:5432/db
  310   200 /usr/bin/git clone https://x-access-token:{GH_PASS}@github.com/org/repo.git
  320   200 /usr/bin/python3 --hf-token-for-the-model-download-cache=hf_{HF_BODY} run
  330   200 /usr/bin/aws --aws-access-key-id-for-the-deploy-role=AKIA{AK_BODY} s3
"""


def windows(secret: str, size: int = 8) -> list[str]:
    """Every run of `size` characters of `secret`: none of them may show anywhere."""
    return [secret[i : i + size] for i in range(len(secret) - size + 1)]


def leaked(text: str, *secrets: str) -> list[str]:
    return [part for secret in secrets for part in windows(secret) if part in text]


def test_the_tree_scrubs_each_whole_word_before_it_cuts_one() -> None:
    got = tmux.tree(LEAKS, 200, 30, 2, 60)
    assert got == [
        "codex resume",
        "  psql postgresql://<secret>@127.0.0.1:5432/db",
        "  git clone https://<secret>@github.com/org/repo.git",
        "  python3 --hf-token-for-the-model-download-cache=<secret> run",
        "  aws --aws-access-key-id-for-the-deploy-role=<secret> s3",
    ]


def test_no_part_of_a_long_words_secret_reaches_the_finding() -> None:
    lines = watch.diagnostic(
        "plc-0003", 0.0, headline="h", watch_state="w", activity="a",
        tree=tmux.tree(LEAKS, 200, 30, 2, 60), pane=None,
    )  # fmt: skip
    sent = "\n".join(e["line"] for e in watch.log_entries("plc-0003", lines))
    assert leaked(sent, HEX64, GH_PASS, HF_BODY, AK_BODY) == []
    assert "supersecret" not in sent


def test_a_word_in_the_hubs_credential_format_is_withheld_whole() -> None:
    credential = "mty1." + "a" * 22 + "." + "b" * 43
    listing = f"  200 100 codex resume\n  300 200 /usr/bin/env --cred={credential} x\n"
    assert tmux.tree(listing, 200, 30, 2, 60) == ["codex resume", "  env <withheld> x"]


# An opaque secret: no prefix, no header, nothing a scrub recognizes by its form
# (maity-review-codex-001's review of #2847). Only its place can give it away.
OPAQUE = "Zq8vN3xLp2WmK7rT"
NARROW = f"""\
  200   100 codex resume
  300   200 /usr/bin/env PGPASSWORD={OPAQUE} psql
  310   200 /usr/bin/mysql --password={OPAQUE} db
  320   200 /usr/bin/mysql --password {OPAQUE}
  330   200 /usr/bin/curl -u admin:{OPAQUE} https://h/x
  340   200 /usr/bin/curl --user=admin:{OPAQUE} https://h/x
  350   200 /usr/bin/sshpass x y z
"""


def test_the_tree_withholds_assignments_secret_flags_and_user_passwords() -> None:
    assert tmux.tree(NARROW, 200, 30, 2, 60) == [
        "codex resume",
        "  env PGPASSWORD=<withheld> <withheld>",
        "  mysql --password=<secret> <withheld>",
        "  mysql --password <secret>",
        "  curl -u <secret> (+1 words)",
        "  curl --user=<secret> <withheld>",
        "  sshpass x y (+1 words)",
    ]
    assert watch.DIAG_TREE_WORDS == 2


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        (f"export AWS_SECRET_ACCESS_KEY={OPAQUE}", "export AWS_SECRET_ACCESS_KEY=<withheld>"),
        (f"PGPASSWORD={OPAQUE}", "PGPASSWORD=<withheld>"),
        (f"$ export TOKEN='{OPAQUE} x'", "$ export TOKEN=<withheld>"),
        (f'  DB_PASS="{OPAQUE}"  ', "  DB_PASS=<withheld>"),
    ],
)
def test_a_pane_line_that_is_only_an_assignment_is_withheld(line: str, shown: str) -> None:
    text = [said for _, said in watch.diagnostic(
        "plc-0003", 0.0, headline="h", watch_state="w", activity="a", tree=None, pane=[line],
    )]  # fmt: skip
    assert text[-1] == f"plc-0003: diagnostic pane: {shown}"


def test_a_pane_line_with_a_credential_past_the_cut_is_withheld_whole() -> None:
    credential = "mty1." + "a" * 22 + "." + "b" * 43
    line = "x" * 190 + " " + credential  # the cut at 200 would leave `mty1.aaaa` alone
    text = [said for _, said in watch.diagnostic(
        "plc-0003", 0.0, headline="h", watch_state="w", activity="a", tree=None, pane=[line],
    )]  # fmt: skip
    assert text[-1] == "plc-0003: diagnostic pane: <line withheld: a credential>"


# maity-review-codex-001's second review of #2847: a quoted value after a flag named for a
# secret kept its quotes on the pane, which the value pattern stopped at (P1), and a line was
# cut to the scrub's head before the credential check and the assignment reading (P2).
OPAQUE2 = "Hq7Lw2Vb9Xc4"


def pane_said(line: str) -> str:
    text = [said for _, said in watch.diagnostic(
        "plc-0003", 0.0, headline="h", watch_state="w", activity="a", tree=None, pane=[line],
    )]  # fmt: skip
    return text[-1].removeprefix("plc-0003: diagnostic pane: ")


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        (f'mysql --password "{OPAQUE} value {OPAQUE2}" db', "mysql --password <secret>"),
        (f"mysql --password='{OPAQUE} {OPAQUE2}' db", "mysql --password=<secret>"),
        (f"run --token='abc {OPAQUE2}'", "run --token=<secret>"),
        (f'run --api-key "{OPAQUE2}"', "run --api-key <secret>"),
        # Since the third review the rest of the line goes too (see below).
        (f'run --api-key "x" {OPAQUE2}', "run --api-key <secret>"),
        (f'run -–api-key "{OPAQUE} {OPAQUE2}"', "run -?api-key <secret>"),  # pasted
        (f'run --db-secret=ab"{OPAQUE} {OPAQUE2}" x', "run --db-secret=<secret>"),
        (f'mysql --password "{OPAQUE} {OPAQUE2}', "mysql --password <secret>"),  # no closing "
        (f"curl -u 'admin:{OPAQUE} {OPAQUE2}' https://h/x", "curl -u <secret>"),
    ],
)
def test_a_quoted_secret_flag_value_is_withheld_whole_on_the_pane(line: str, shown: str) -> None:
    said = pane_said(line)
    assert said == shown
    assert OPAQUE2 not in said and OPAQUE not in said


@pytest.mark.parametrize(
    "line",
    [
        'export DB_PASS="' + f"{OPAQUE} " + "long quoted value " * 15 + f'{OPAQUE2}"',
        f'KEY=ab"{OPAQUE} {OPAQUE2}"',
        f"$ export KEY='x {OPAQUE2}",  # no closing quote
        f'DB_PASS="{OPAQUE} {OPAQUE2}"' + f"'more {OPAQUE2}'",
    ],
)
def test_a_quoted_assignment_is_withheld_whatever_its_length_or_quoting(line: str) -> None:
    said = pane_said(line)
    assert said.endswith("=<withheld>")
    assert OPAQUE not in said and OPAQUE2 not in said


# maity-review-codex-001's third review of #2847 (f1e5669c6): a backslash was an ordinary
# character to the value pattern, so an escaped space ended an unquoted value and an escaped
# quote closed a quoted one, and the value's tail showed. From where a secret's value begins,
# the rest of the pane line is withheld; where the value ends is never read.
@pytest.mark.parametrize(
    ("line", "shown", "hidden"),
    [
        (r"mysql --password abc\ def", "mysql --password <secret>", ["abc", "def"]),
        (r'mysql --password "ab\"cd ef"', "mysql --password <secret>", ["cd", "ef"]),
        (r"DB_PASS=ab\ cd", "DB_PASS=<withheld>", ["ab", "cd"]),
        (r'export TOKEN="x\"y z"', "export TOKEN=<withheld>", ["y", "z"]),
        (f"run --token $'a {OPAQUE2}'", "run --token <secret>", [OPAQUE2]),
        (f"run --token=$'a\\' {OPAQUE2}'", "run --token=<secret>", [OPAQUE2]),
        (f"curl -u admin:ab\\ {OPAQUE2} https://h/x", "curl -u <secret>", [OPAQUE2, "https"]),
        (f'$ DB_PASS="{OPAQUE}" psql -h host', "$ DB_PASS=<withheld>", [OPAQUE, "psql", "host"]),
        (f"mysql --password={OPAQUE} db", "mysql --password=<secret>", [OPAQUE, "db"]),
        # After a leading `env` or `sudo` (`sudo -E`): from the first assignment's value on.
        (r"env DB_PASS=ab\ cd psql", "env DB_PASS=<withheld>", ["ab", "cd", "psql"]),
        ('$ sudo DB_PASS="x y" cmd', "$ sudo DB_PASS=<withheld>", ["x", "y", "cmd"]),
        ("env A=1 DB_PASS=x cmd", "env A=<withheld>", ["DB_PASS", "x", "cmd"]),
        (f"# sudo -E TOKEN={OPAQUE} run", "# sudo -E TOKEN=<withheld>", [OPAQUE, "run"]),
    ],
)
def test_the_rest_of_a_pane_line_from_a_secrets_value_on_is_withheld(
    line: str, shown: str, hidden: list[str]
) -> None:
    said = pane_said(line)
    assert said == shown
    tail = said.split("<", 1)[1]
    assert [part for part in hidden if part in tail] == []


@pytest.mark.parametrize(
    "line",
    [
        "codex --max-tokens 4000 --token-file x",
        "git push -u origin main",
        "https://github.com/org/repo/pull/12",
        "status: count=3 state=idle",
        "use --token",
        "envelope count=3",
        "sudo make install",
        "$ env",
    ],
)
def test_a_pane_line_without_a_secrets_value_is_kept_whole(line: str) -> None:
    assert pane_said(line) == line


# maity-review-agy-007's notes on f1e5669c6: every path that recognizes a secret's value in a
# command line withholds the words after it, curl's attached `-uuser:pass` and a word withheld
# early (longer than the scrub reads, or in the hub's credential format) included.
CRED_WORD = "mty1." + "a" * 22 + "." + "b" * 43
W, S = watch.WITHHELD, watch.SCRUBBED


@pytest.mark.parametrize(
    ("words", "shown"),
    [
        (["curl", "-uadmin:pa", "ss", "x"], ["curl", f"-u{S}", W, W]),
        (["run", "--" + "x-" * (watch.SCRUB_INPUT_MAX // 2) + "password", OPAQUE, "x"],
         ["run", W, W, W]),
        (["run", "--token=" + "a" * 5000, "next"], ["run", W, W]),
        (["env", f"TOKEN={CRED_WORD}", "psql"], ["env", W, W]),
        # Nothing recognized: a credential word alone withholds only itself.
        (["run", CRED_WORD, "next"], ["run", W, "next"]),
        (["git", "push", "-u", "origin"], ["git", "push", "-u", "origin"]),
    ],
)  # fmt: skip
def test_every_recognized_secret_in_a_command_line_withholds_the_later_words(
    words: list[str], shown: list[str]
) -> None:
    assert watch.diag_words(words, 60) == shown


def test_a_credential_anywhere_in_a_long_pane_line_withholds_it_whole() -> None:
    credential = "mty1." + "a" * 22 + "." + "b" * 43
    assert pane_said("y" * 300 + " " + credential) == watch.LINE_WITHHELD
    assert pane_said("y " * 1500 + credential) == watch.LINE_WITHHELD  # within the bound


def test_a_pane_line_longer_than_the_scrub_reads_is_withheld_whole() -> None:
    credential = "mty1." + "a" * 22 + "." + "b" * 43
    too_long = "<line withheld: too long>"
    # A quoted assignment whose closing quote lay past the head: read in part, it was no
    # assignment, and its value's start went out.
    long_value = f'export DB_PASS="{OPAQUE} ' + "w " * watch.SCRUB_INPUT_MAX + '"'
    assert OPAQUE not in pane_said(long_value)
    assert pane_said(long_value) == too_long
    past_head = "y " * (watch.SCRUB_INPUT_MAX // 2 + 10) + credential
    assert pane_said(past_head) == too_long
    assert pane_said("z" * (watch.SCRUB_INPUT_MAX + 1)) == too_long
    assert pane_said("z" * watch.SCRUB_INPUT_MAX) == "z" * 197 + "..."


def test_the_words_after_a_secret_value_in_a_command_line_are_withheld() -> None:
    """`ps` prints argv without its quotes, so where a value with spaces ends is unknown: from
    a secret flag's value or an assignment on, every shown word is withheld."""
    listing = (
        "  200 100 codex resume\n"
        f"  300 200 /usr/bin/mysql --password {OPAQUE} value {OPAQUE2}\n"
        f"  310 200 /usr/bin/run --token={OPAQUE} {OPAQUE2}\n"
        f"  320 200 /usr/bin/env DB_PASS={OPAQUE} {OPAQUE2} psql\n"
        f"  330 200 /usr/bin/curl --user admin:{OPAQUE} {OPAQUE2}\n"
        "  340 200 /usr/bin/git push -u origin main\n"
    )
    got = tmux.tree(listing, 200, 30, 4, 60)
    assert got == [
        "codex resume",
        "  mysql --password <secret> <withheld> <withheld>",
        "  run --token=<secret> <withheld>",
        "  env DB_PASS=<withheld> <withheld> <withheld>",
        "  curl --user <secret> <withheld>",
        "  git push -u origin main",
    ]
    assert OPAQUE2 not in "\n".join(tmux.tree(listing, 200, 30, 2, 60))
    # A word that holds a space (a caller other than `ps`): the value word goes whole.
    spaced = f"{OPAQUE} {OPAQUE2}"
    got = watch.diag_words(["mysql", "--password", spaced, "x"], 60)
    assert got == ["mysql", "--password", "<secret>", "<withheld>"]
    assert watch.diag_words(["run", f"--token={spaced}"], 60) == ["run", "--token=<secret>"]


def test_the_pane_tail_joins_wrapped_lines(tmp_path: Path) -> None:
    """`capture-pane -J`: a line tmux wrapped at the pane's width comes back whole, so the scrub
    and the credential check see the whole secret (maity-review-agy-007's review, P1-2)."""
    seen: list[list[str]] = []

    def run(argv: Any) -> subprocess.CompletedProcess[str]:
        seen.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, "a\n", "")

    backend = tmux.Tmux(tmp_path / "s", tmp_path / "c", "/h", "/bin", tmp_path, run=run)
    assert backend.pane_tail("s_1", 40) == ["a"]
    assert seen[0][seen[0].index("capture-pane") :] == ["capture-pane", "-p", "-J", "-t", "=s_1:"]


@pytest.mark.parametrize(
    ("line", "scrubbed"),
    [
        # A password with `@` or `?` in it: up to the last `@` before the path (redact.py).
        ("clone https://user:p@ss?w0rd@host.example/o/r",
         "clone https://<secret>@host.example/o/r"),
        ("Proxy-Authorization: Basic dXNlcjpwYXNz", "Proxy-Authorization: <secret>"),
        (f"-H X-Api-Key: {OPAQUE}", "-H X-Api-Key: <secret>"),
        (f"PRIVATE-TOKEN: {OPAQUE} next", "PRIVATE-TOKEN: <secret> next"),
        (f"curl -u admin:{OPAQUE} https://h/x", "curl -u <secret> https://h/x"),
        (f"curl --user admin:{OPAQUE}", "curl --user <secret>"),
        (f"mysql --db-password={OPAQUE} x", "mysql --db-password=<secret> x"),
        (f"run --token {OPAQUE}", "run --token <secret>"),
        # A Maity link's token, as redact.safe_url masks it; the query goes too.
        ("open https://hub.example/join/AbCdEfGhIjKlMnOpQrStUv now",
         "open https://hub.example/join/<token> now"),
        ("https://hub.example/r/AbCdEfGhIjKlMnOpQrStUv", "https://hub.example/r/<token>"),
        ("https://hub.example/i/AbCdEfGhIjKlMnOpQrStUv", "https://hub.example/i/<token>"),
        ("https://hub.example/invite/AbCdEf", "https://hub.example/invite/<token>"),
        ("https://hub.example/runners/pair/AbCdEf", "https://hub.example/runners/pair/<token>"),
        ("https://hub.example/mail/verify/AbCdEf", "https://hub.example/mail/verify/<token>"),
        ("https://join.example/AbCdEfGhIjKlMnOpQrStUv", "https://join.example/<token>"),
        (f"https://h.example/cb?access_token={OPAQUE}", "https://h.example/cb"),
    ],
)  # fmt: skip
def test_scrub_covers_the_reviews_further_forms(line: str, scrubbed: str) -> None:
    assert watch.scrub(line) == scrubbed


@pytest.mark.parametrize(
    "line",
    [
        "codex --max-tokens 4000 --token-file x",
        "git push -u origin main",
        "https://github.com/org/repo/pull/12",
    ],
)
def test_scrub_leaves_flags_and_urls_without_a_secret_alone(line: str) -> None:
    assert watch.scrub(line) == line
