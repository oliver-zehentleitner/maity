"""The runner's watch, its pure parts (docs/api.md §15.14 "The runner's watch", §15.7 "A
finding" and "The runner's log lines"; card tsk-bzmd0avm4yhb).

The hub supplies the facts on each placement the runner reads (`session`); the runner sees
the process, its exit code and the pane. This module turns them into a trigger, a cause and a
`finding`, and builds the finding's `log` from the runner's own notes about the placement. It
reads no file, runs no process and calls no hub: the supervisor gathers the signals and acts.

Times here are seconds since the epoch. "Hub time" is the runner's clock plus the offset it
measured against the hub's `server_time` (§15.8); every comparison with a time the hub sent
is made in hub time.

The closed lists are the hub's (hub/src/maity_hub/placements.py, `FINDING_CAUSES`,
`PANE_CODES`, `SIGNAL_VALUES`, `check_finding`); a value outside them makes the hub refuse the
whole report, so the builders here refuse it first (ValueError: a bug in the caller).
"""

from __future__ import annotations

import math
import re
import threading
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from maity import hub, redact, sign
from maity.stamp import WIRE_TIMESTAMP as WIRE_TIMESTAMP
from maity.stamp import parse_stamp as _parse_utc
from maity.stamp import stamp as _stamp

# --- the closed lists (§15.7) ----------------------------------------------------------------

CAUSES = (
    "harness_exited",
    "not_waiting",
    "wait_deaf",
    "never_joined",
    "usage_limit",
    "login_invalid",
    "pickup_refused",
    "unknown",
)
# The causes whose reaction is a restart: only they count toward `auto_restarts` (§15.14,
# "The second failure stops").
RESTART_CAUSES = ("harness_exited", "wait_deaf", "never_joined", "unknown")
PANE_CODES = ("usage_limit", "login_prompt", "question_prompt")
PROCESS = ("alive", "gone")
BELOW = ("waiting", "working", "idle", "unknown")
LOGIN = ("ok", "needed", "unknown")
PANE_MATCH_MAX = 8

# The triggers, which are also the `hung` details the watch reports (§15.7).
NOT_LISTENING = "not_listening"
NEVER_JOINED = "never_joined"

# `finding.log` (§15.7): at most 200 entries, each line 1 to 1024 bytes of printable ASCII,
# 24 KiB together; a longer line is cut at 1021 bytes and ends with `...`.
LOG_LINES_MAX = 200
LOG_LINE_BYTES = 1024
LOG_TOTAL_BYTES = 24 * 1024
CUT_AT = LOG_LINE_BYTES - 3
# What of a line the scrub reads at most. Longer than any line that is sent, so a secret the
# scrub has to see always lies within it; it only bounds the work on a runaway line.
SCRUB_INPUT_MAX = 4 * LOG_LINE_BYTES

# The form §1.1 gives every timestamp: `2026-11-20T20:26:00Z`, whole seconds, `Z`.
# WIRE_TIMESTAMP is re-exported from maity.stamp.


def stamp(moment: float) -> str:
    """`moment` in the wire form of §1.1 (whole seconds, `Z`), as the hub requires of a
    finding's times."""
    return _stamp(moment)


def parse_stamp(value: Any) -> float | None:
    """A timestamp the hub sent, in the wire form only; None for anything else (an offset, a
    fraction, an epoch, a date that does not exist)."""
    at = _parse_utc(value, strict=True)
    return None if at is None else at.timestamp()


def offset_from(server_time: Any, received_at: float) -> float | None:
    """The hub's clock minus the runner's, from a `server_time` (§15.8) the runner received at
    `received_at` on its own clock; None when `server_time` is not a wire-form timestamp."""
    hub_at = parse_stamp(server_time)
    return None if hub_at is None else hub_at - received_at


# --- what the hub says about the agent (§15.8 `session`) -------------------------------------


@dataclass(frozen=True)
class SessionFacts:
    """A placement's `session` as the runner reads it, its times in hub time."""

    started_at: float | None
    not_listening_since: float | None
    paused: bool
    dormant: bool

    @property
    def resting(self) -> bool:
        """Someone decided this agent should rest: the watch does nothing for it (§15.14)."""
        return self.paused or self.dormant


def takes_finding(placement: dict[str, Any]) -> bool:
    """Whether the hub takes `finding`: its placements carry the `session` key, `null`
    included (§15.8). An older hub refuses a report with a field it does not know."""
    return "session" in placement


def session_facts(placement: dict[str, Any]) -> SessionFacts | None:
    """The placement's `session`; None for a foreign placement (`session: null`), a hub
    without it, or a value not in the contract's form, for which the watch has no trigger."""
    raw = placement.get("session")
    if not isinstance(raw, dict):
        return None
    paused, dormant = raw.get("paused"), raw.get("dormant")
    if not isinstance(paused, bool) or not isinstance(dormant, bool):
        return None
    times: list[float | None] = []
    for key in ("started_at", "not_listening_since"):
        value = raw.get(key)
        parsed = parse_stamp(value)
        if value is not None and parsed is None:
            return None
        times.append(parsed)
    return SessionFacts(times[0], times[1], paused, dormant)


def trigger(
    facts: SessionFacts | None,
    *,
    interactive: bool,
    run_started: float | None,
    hub_now: float,
    grace: float,
    join_within: float,
    watched_since: float | None = None,
) -> str | None:
    """Which trigger holds now (§15.14, "When it looks"), or None. All times in hub time,
    `grace` and `join_within` in seconds; `run_started` is when the runner started the harness
    for this run, None when it does not know (a session it adopted). `watched_since` is when
    the runner began to watch this session: the run's start, or the adoption of a session it
    found after its own restart; None takes `run_started`.

    - `never_joined`: `join_within` has passed since the run started and no session of the
      placement's credential started since then. It goes first when both hold: an episode
      that began before this run belongs to an earlier session, and that no session started
      since is the truer finding.
    - `not_listening`: interactive only, the session has been not listening for `grace`. The
      grace counts from the later of the episode's start and `watched_since` (the runner's
      decisions, cli/context/runner.md): right after a restart the hub may still report the
      earlier session's episode, which would otherwise trigger again at once; and after the
      runner's own restart (an upgrade) every session already quiet for longer than the grace
      would be acted on at once. `never_joined` keeps to `run_started`, so an adopted session,
      whose start is unknown, never gets it. The hub's times have whole seconds (§1.1), so a
      session that started in the same second as the run counts as joined (Codex A1940)."""
    if facts is None or facts.resting:
        return None
    if (
        run_started is not None
        and hub_now - run_started >= join_within
        and (facts.started_at is None or facts.started_at < math.floor(run_started))
    ):
        return NEVER_JOINED
    since = facts.not_listening_since
    earliest = run_started if watched_since is None else watched_since
    if interactive and since is not None:
        if earliest is not None:
            since = max(since, earliest)
        if hub_now - since >= grace:
            return NOT_LISTENING
    return None


# --- the pane's signatures (§15.7, the pane codes) ------------------------------------------


@dataclass(frozen=True)
class PaneSignature:
    """Lines that together show a pane code in one harness's pane, verified on a real run of
    each of `versions`. Every one of `lines` must be on the screen as a whole line of its own
    (`Tmux.pane_lines`), so the same words quoted in source, a diff or a log, which share their
    line with other characters, never match (review A3053)."""

    harness: str
    versions: tuple[str, ...]
    code: str
    lines: tuple[str, ...]


# Only signatures verified on a real run of that harness and version (the lead's ruling on
# tsk-bzmd0avm4yhb): a harness or version without one matches nothing. A pane match is a signal
# only; it never decides a cause.
# - codex 0.172.0, `login_prompt`: the sign-in onboarding of a codex-home with no login, read
#   by ops from `tmux capture-pane -p` on a host, 2026-12-01 (tsk-c1jqteyv1wza). Three lines
#   of its menu that no selection moves: the question, the last option's description and the
#   footer. Not the welcome, which another screen could repeat, nor an option's own line,
#   which the cursor's `>` changes.
PANE_SIGNATURES: tuple[PaneSignature, ...] = (
    PaneSignature(
        "codex", ("0.172.0",), "login_prompt",
        ("Choose how you want to use Codex.", "Use an API key or another provider",
         "Press enter to continue"),
    ),
)  # fmt: skip


def _signatures_for(
    harness: str, version: str | None, signatures: Sequence[PaneSignature]
) -> list[PaneSignature]:
    if version is None:  # a version nobody verified a signature on
        return []
    return [s for s in signatures if s.harness == harness and version in s.versions]


def pane_texts(
    harness: str, version: str | None, signatures: Sequence[PaneSignature] = PANE_SIGNATURES
) -> tuple[str, ...]:
    """The lines to look for in this harness's pane at this version (`Tmux.pane_lines`)."""
    found = _signatures_for(harness, version, signatures)
    return tuple(dict.fromkeys(line for s in found for line in s.lines))


def pane_match(
    harness: str,
    version: str | None,
    shown: Iterable[str] | None,
    signatures: Sequence[PaneSignature] = PANE_SIGNATURES,
) -> list[str]:
    """The pane codes the shown lines stand for, each once, in the contract's order: a code
    whose signature has every one of its lines shown. `[]` when the pane could not be read
    (`shown` None) or nothing matched."""
    if shown is None:
        return []
    seen = set(shown)
    codes = {
        s.code for s in _signatures_for(harness, version, signatures)
        if all(line in seen for line in s.lines)
    }  # fmt: skip
    return [code for code in PANE_CODES if code in codes]


# --- the signals, the cause and the finding ---------------------------------------------------


def _exit_code_ok(value: Any) -> bool:
    return value is None or (
        isinstance(value, int) and not isinstance(value, bool) and -(2**31) <= value < 2**31
    )


def signals(
    *,
    process: str,
    exit_code: int | None,
    below: str,
    pane_match: Sequence[str],
    login: str,
    pickup_code: str | None,
) -> dict[str, Any]:
    """`finding.signals` (§15.7), every key present. A process that is `alive` has no exit
    code; one that is `gone` has nothing below it (`unknown`). ValueError for a value outside
    the hub's lists or forms."""
    if process not in PROCESS:
        raise ValueError(f"process: {process!r}")
    if below not in BELOW:
        raise ValueError(f"below: {below!r}")
    if login not in LOGIN:
        raise ValueError(f"login: {login!r}")
    if not _exit_code_ok(exit_code):
        raise ValueError(f"exit_code: {exit_code!r}")
    codes = list(pane_match)
    if (
        len(codes) > PANE_MATCH_MAX
        or len(set(codes)) != len(codes)
        or any(code not in PANE_CODES for code in codes)
    ):
        raise ValueError(f"pane_match: {codes!r}")
    if pickup_code is not None and not (
        isinstance(pickup_code, str) and hub.ERROR_CODE.fullmatch(pickup_code)
    ):
        raise ValueError("pickup_code: not in the code form")
    return {
        "process": process,
        "exit_code": exit_code if process == "gone" else None,
        "below": below if process == "alive" else "unknown",
        "pane_match": codes,
        "login": login,
        "pickup_code": pickup_code,
    }


def diagnose(
    trigger_: str,
    found: dict[str, Any],
    *,
    limit_exit: bool,
    quiet_for: float | None,
    tool_call_max: float,
) -> str | None:
    """The first cause that fits (§15.14, "The diagnosis"), or None while a process other
    than `maity wait` runs below the harness and the session has been not listening for less
    than `tool_call_max` seconds (`quiet_for`, from the episode's start): that is work, and
    the runner looks again at its next pass.

    `limit_exit` is the harness adapter's recognition of a limit exit (the supervised loop's
    exit for its provider's limit); a pane match decides neither `usage_limit` nor
    `login_invalid`, and a harness without a login probe (`login: unknown`) never gets
    `login_invalid`."""
    if found["login"] == "needed":
        return "login_invalid"
    if limit_exit:
        return "usage_limit"
    if found["process"] == "gone":
        return "harness_exited"
    if trigger_ == NOT_LISTENING:
        below = found["below"]
        if below == "waiting":
            return "wait_deaf"
        if below == "idle":
            return "not_waiting"
        if below == "working":
            return "unknown" if quiet_for is not None and quiet_for >= tool_call_max else None
        return "unknown"
    if trigger_ == NEVER_JOINED:
        return "never_joined"
    return "unknown"


def finding(
    cause: str, seen_at: float, found: dict[str, Any], log: Sequence[dict[str, str]] = ()
) -> dict[str, Any]:
    """`finding` for a status report (§15.7): `seen_at` in hub time, `found` from `signals`,
    `log` from `log_entries` and left out when it holds no line."""
    if cause not in CAUSES:
        raise ValueError(f"cause: {cause!r}")
    built: dict[str, Any] = {"cause": cause, "seen_at": stamp(seen_at), "signals": dict(found)}
    if log:
        built["log"] = [dict(entry) for entry in log]
    return built


def may_restart(
    restarts: Sequence[float], now: float, window: float, auto_restarts: int
) -> tuple[bool, list[float]]:
    """Whether the watch may restart once more (§15.14, "The second failure stops"): fewer
    than `auto_restarts` of its restarts in the last `window` seconds. Also the restarts still
    in the window, the list the runner keeps."""
    recent = [at for at in restarts if now - at < window]
    return len(recent) < auto_restarts, recent


def hung_report(trigger_: str, held: bool) -> tuple[str, str, str]:
    """The state, reason and detail of a restart cause's report: `exited` when the runner
    starts it again, `failed` when the cap holds it (§15.14)."""
    return ("failed" if held else "exited", "hung", trigger_)


# --- the runner's notes and `finding.log` -----------------------------------------------------


class Notes:
    """The runner's own lines about each placement, the newest LOG_LINES_MAX of each, in
    memory only (the lead's ruling: lost when the runner restarts). Only lines the runner
    writes here can reach `finding.log`; every line starts with its placement's id."""

    def __init__(self, keep: int = LOG_LINES_MAX) -> None:
        self._keep = keep
        self._lock = threading.Lock()
        self._lines: dict[str, deque[tuple[float, str]]] = {}

    def add(self, placement: str, at: float, text: str) -> str:
        """Keep `<placement>: <text>`, written at `at`; returns the line for the service log."""
        line = f"{placement}: {text}"
        with self._lock:
            self._lines.setdefault(placement, deque(maxlen=self._keep)).append((at, line))
        return line

    def entries(self, placement: str) -> list[tuple[float, str]]:
        with self._lock:
            return list(self._lines.get(placement, ()))

    def forget(self, placement: str) -> None:
        with self._lock:
            self._lines.pop(placement, None)


def printable(text: str) -> str:
    """Every character outside printable ASCII (0x20 to 0x7E) written as `?`."""
    return "".join(c if " " <= c <= "~" else "?" for c in text)


# The scrub (security review A1838, note nte-46y7xkgz9njk): the hub's guard knows only the
# hub's own credential format, so the runner replaces other secrets itself. Each pattern
# starts at a word boundary of its own (`tsk-…` is no `sk-` key); a match becomes `<secret>`
# and the line is kept (the lead's ruling).
_LEFT = r"(?<![A-Za-z0-9_-])"
# The scrub reads the raw line, before anything is written as ASCII (Gemini A1958), so a
# token's tail runs on through a non-ASCII character in it: a token split by one is replaced
# whole, not up to that character.
_TAIL = r"[A-Za-z0-9_.\-\u0080-\U0010ffff]+"
_SECRET = re.compile(
    _LEFT
    + r"(?:"
    + r"gh[pousr]_" + _TAIL  # GitHub: personal, OAuth, user, server, refresh tokens
    + r"|github_pat_" + _TAIL  # GitHub: fine-grained personal tokens
    + r"|glpat-" + _TAIL  # GitLab personal tokens
    + r"|sk-" + _TAIL  # Anthropic (sk-ant-), OpenAI (sk-, sk-proj-), OpenRouter, Moonshot
    + r"|xai-" + _TAIL  # xAI (opencode with Grok)
    + r"|AIza" + _TAIL  # Google API keys (antigravity)
    + r"|ya29\." + _TAIL  # Google OAuth access tokens
    + r"|(?:AKIA|ASIA)[A-Z0-9]{16}[A-Za-z0-9]*"  # AWS access key ids
    + r"|xox[abprs]-[A-Za-z0-9-]+"  # Slack tokens
    # Underscore prefixes (security review A1942), each with a minimum length so a name such
    # as `hf_hub_download` is no key: Stripe secret and restricted keys, Hugging Face, npm.
    + r"|(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"
    + r"|hf_[A-Za-z0-9]{20,}"
    + r"|npm_[A-Za-z0-9]{20,}"
    + r")"
)  # fmt: skip
# The userinfo of a URL, `scheme://user:pass@host` or `scheme://token@host`: it becomes
# `<secret>`, the scheme and the host stay (security review A1942). Up to the last `@` before
# the path or whitespace, as maity.redact takes it, so a password with an `@` or a `?` in it
# goes whole (maity-review-agy-007's review of #2847, P2).
_USERINFO = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]*://)[^/\s]*@")
# A URL after its userinfo is out: masked as maity.redact.safe_url masks a link maity names, so
# a Maity link's token (`/join/…`, `/r/…`, `/i/…`, `/invite/…`, `…/pair/…`, `/mail/…/…`, a join
# host's lone segment) reads `<token>`, and the query and the fragment go.
_URL = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]*://)(<secret>@)?([^\s\"'<>`]*)")
# `Authorization: <scheme> <value>` or `authorization=<value>`: the value, with its scheme.
# Quoted too: `authorization='…'`, `"Authorization": "Bearer …"` (Gemini review A1941). Also
# `Proxy-Authorization` and the token headers `X-Api-Key` and `PRIVATE-TOKEN` (GitLab).
_AUTHORIZATION = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])((?:proxy-)?authorization[\"']?\s*[:=]\s*[\"']?)"
    r"(?:[a-z][a-z0-9-]*\s+)?[^\s,;\"'<>]+"
)
# The token headers have no scheme: the value alone.
_TOKEN_HEADER = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])((?:x-api-key|private-token)[\"']?\s*[:=]\s*[\"']?)[^\s,;\"'<>]+"
)
_BEARER = re.compile(r"(?i)(?<![A-Za-z0-9_-])(bearer\s+)[A-Za-z0-9._~+/=\-\u0080-\U0010ffff]+")
# A secret flag's value in a line the scrub reads: unquoted characters and quoted runs, a quoted
# run whole across its spaces up to its closing quote, or to the end of the line where there is
# none. The runner's own lines hold no shell text; a pane line's value is never read this way
# but withheld with the rest of its line first (`_PANE_VALUE`), since a backslash or another
# quoting form leaves its end ambiguous (maity-review-codex-001's third review of #2847).
_SHELL_VALUE = r"""(?:"[^"]*(?:"|\Z)|'[^']*(?:'|\Z)|[^\s"'])+"""
# A flag named for a secret (`--password`, `--db-password`, `--token`, `--api-key`); a dash may
# be one a word processor made of `-` (`–api-key`, pasted).
_FLAG_NAME = (
    r"[-\u2010-\u2015\u2212]{1,2}(?:[a-z0-9]+-)*(?:password|passwd|pass|secret|token|api-?key"
    r"|auth)"
)
# Such a flag and its value (`--password=…`, `--db-password …`, `--token '…'`), and curl's `-u
# user:pass` / `--user user:pass`: the value, whatever its form, since an opaque one has none to
# recognize (maity-review-codex-001's review of #2847).
_SECRET_FLAG = re.compile(r"(?i)(?<![A-Za-z0-9_-])(" + _FLAG_NAME + r"(?:=|\s+))" + _SHELL_VALUE)
_USER_PASS = re.compile(
    r"(?<![A-Za-z0-9_-])(-u\s*|--user(?:=|\s+))(?=[\"']?[^\s:\"']+:)" + _SHELL_VALUE
)
# A path that holds a user's name: under /home/<user>, /Users/<user>, C:\Users\<user> or
# C:/Users/<user>, or /root. The whole path becomes `<path>`, the only form a path may take in
# a log line (§15.7); the path is the run of characters between these stops.
_PATH_TOKEN = re.compile(r"[^\s\"'`<>|=,;()\[\]{}]+")
# `Users` in any case (`C:\USERS\…`, `c:/users/…`: Windows and macOS ignore it; A1941).
_USER_DIR = re.compile(r"[\\/](?:home|(?i:users))[\\/][^\\/]|[\\/]root(?![A-Za-z0-9_-])")


def _path(found: re.Match[str]) -> str:
    return "<path>" if _USER_DIR.search(found.group(0)) else found.group(0)


def _url(found: re.Match[str]) -> str:
    scheme, userinfo, rest = found.group(1), found.group(2) or "", found.group(3)
    if not rest:
        return found.group(0)
    masked = redact.safe_url(scheme + rest)
    if masked.lower().startswith(scheme.lower()):
        return scheme + userinfo + masked[len(scheme) :]
    return scheme + userinfo + "<token>"  # nothing urlsplit reads: none of it is kept


def scrub(line: str) -> str:
    """`line` with forge tokens, provider keys, authorization and token header values, a
    URL's userinfo, query and link token, a secret flag's value and paths holding a user's
    name replaced by `<secret>`, `<token>` and `<path>`."""
    line = _USERINFO.sub(r"\1<secret>@", line)
    line = _URL.sub(_url, line)
    line = _SECRET.sub("<secret>", line)
    line = _AUTHORIZATION.sub(r"\1<secret>", line)
    line = _TOKEN_HEADER.sub(r"\1<secret>", line)
    line = _BEARER.sub(r"\1<secret>", line)
    line = _USER_PASS.sub(r"\1<secret>", line)
    line = _SECRET_FLAG.sub(r"\1<secret>", line)
    return _PATH_TOKEN.sub(_path, line)


# A diagnostic (cli/context/runner.md, "The watch reports a diagnostic"): its bounds, so it
# stays well inside `finding.log`'s 200 lines and 24 KiB (`log_entries` then leaves out the
# oldest of the runner's notes first, never the diagnostic, which comes last).
DIAG_TREE_LINES = 30  # the process tree, the harness first
# Words of a command line after the program's base name: 2, not the first version's 4, so a
# positional value further on (an opaque password no scrub can recognize) never shows
# (maity-review-codex-001's review of #2847); the watch line already says `below waiting`
# where a `maity wait` runs, so its own words need not show.
DIAG_TREE_WORDS = 2
DIAG_WORD_WIDTH = 60  # characters of one such word, cut only after the scrub
DIAG_PANE_LINES = 40  # the pane's last lines
DIAG_LINE_WIDTH = 200  # characters of one line of the tree or the pane, after the scrub
WITHHELD = "<withheld>"
SCRUBBED = "<secret>"  # what the scrub writes in a secret's place
LINE_WITHHELD = "<line withheld: a credential>"
LINE_TOO_LONG = "<line withheld: too long>"
# An environment assignment, `NAME=value`, in a command line's word: its value is withheld
# whatever its form. An opaque value has no form a scrub could know it by.
_ASSIGNMENT_WORD = re.compile(r"([A-Za-z_][A-Za-z0-9_]*=).+", re.DOTALL)
# Where a secret's value begins on a pane line: an assignment at the line's start (`NAME=`, also
# after a prompt's `$`, `#`, `>` or `%` and after a leading `export`, `env`, `sudo` or `sudo -E`;
# the first assignment's value, so `env A=1 B=2 cmd` keeps `env A=`), a flag named for a secret
# with `=` or a space, or curl's `-u`/`--user` before a word with a `:`; each only where a value
# follows. The rest of the line from there is withheld: where the value ends is never read, since
# an escaped space or quote, `$'…'` and other quoting forms leave it ambiguous (maity-review-
# codex-001's third review of #2847); the line's start up to the value stays. An assignment
# further on (`cmd NAME=…`) is not matched: `name=value` is ordinary output wording.
_PANE_VALUE = re.compile(
    r"(?P<assignment>^\s*(?:[$#>%]\s*)?(?:(?:export|env|sudo(?:\s+-E)?)\s+)?"
    r"[A-Za-z_][A-Za-z0-9_]*=)(?=\S)"
    r"|(?<![A-Za-z0-9_-])(?i:" + _FLAG_NAME + r")(?:=|\s+)(?=\S)"
    r"|(?<![A-Za-z0-9_-])(?:-u\s*|--user(?:=|\s+))(?=[\"']?[^\s:\"']+:)"
)
# A command line's word that is a flag named for a secret, alone (its value the next word) or
# with its value (`--token=…`); and curl's `-u`/`--user`, whose value is a secret only with a
# `:` in it (`git push -u origin` has none).
_SECRET_FLAG_WORD = re.compile(r"(?i)(" + _FLAG_NAME + r")(=.*)?", re.DOTALL)
_USER_FLAG_WORD = re.compile(r"(-u|--user)(=.*)?", re.DOTALL)
# curl's `-u` with its value attached, `-uuser:pass`, as the scrub's `_USER_PASS` reads it.
_USER_ATTACHED_WORD = re.compile(r"-u[\"']?[^\s:\"']+:.*", re.DOTALL)


def _value_word(words: Sequence[str], at: int) -> tuple[int, str]:
    """How a secret's value begins at `words[at]`, and what of the word is kept: 2 for a flag
    named for a secret, alone, so its value is the next word (curl's `-u`/`--user` only where
    that word holds a `:`); 1 for such a flag with its value in the word, after `=` or, for
    `-u`, attached (`--token=<secret>`, `-u<secret>`); 0 for neither."""
    word = words[at]
    flag = _SECRET_FLAG_WORD.fullmatch(word)
    if flag:
        return (1, flag.group(1) + "=" + SCRUBBED) if flag.group(2) else (2, word)
    user = _USER_FLAG_WORD.fullmatch(word)
    if user and user.group(2):
        return (1, user.group(1) + "=" + SCRUBBED) if ":" in user.group(2) else (0, word)
    if user and at + 1 < len(words) and ":" in words[at + 1]:
        return 2, word
    if _USER_ATTACHED_WORD.fullmatch(word):
        return 1, "-u" + SCRUBBED
    return 0, word


def diag_words(words: Sequence[str], width: int) -> list[str]:
    """The words of one process's command line for the diagnostic (`tmux.tree`), the program's
    base name first: each whole word checked and scrubbed before any is cut, so a cut never
    hides a secret's end from the scrub (maity-review-agy-007's review of #2847, P1-1). A word in
    the hub's credential format, or longer than the scrub reads, is withheld whole; an
    assignment keeps its name only (`NAME=<withheld>`), a flag named for a secret its name
    (`--token=<secret>`, `--password <secret>`, curl's `-u<secret>`), and every word after
    either is withheld, also where that word itself was withheld whole: `ps` prints the
    command line without its quotes, so where a value with spaces ends is unknown
    (maity-review-codex-001's second review of #2847, P1). The words are scrubbed
    together, so `Authorization: Bearer …` across words is caught; then each is cut at
    `width`."""
    kept: list[str] = []
    rest = False  # a secret's value has begun: every later word is withheld
    at = 0
    while at < len(words):
        word = words[at]
        how, shown = _value_word(words, at) if kept and not rest else (0, word)
        assigned = _ASSIGNMENT_WORD.fullmatch(word) if kept and not rest else None
        if rest:
            kept.append(WITHHELD)
        elif len(word) > SCRUB_INPUT_MAX or sign.contains_credential(word):
            kept.append(WITHHELD)
            # A secret flag's or an assignment's word withheld whole still starts its value
            # (maity-review-agy-007's notes on f1e5669c6).
            rest = bool(how or assigned)
        elif assigned:
            kept.append(assigned.group(1) + WITHHELD)
            rest = True
        elif how == 1:
            kept.append(shown)
            rest = True
        elif how == 2:
            kept.append(word)
            if at + 1 < len(words):
                kept.append(SCRUBBED)
                at += 1
            rest = True
        else:
            kept.append(word)
        at += 1
    scrubbed = scrub(" ".join(kept)).split()
    return [w if len(w) <= width else w[: width - 3] + "..." for w in scrubbed]


def _diag_text(text: str, pane: bool = False) -> str:
    """One line of the diagnostic from the agents' side, read whole (tmux joins a wrapped line,
    `Tmux.pane_tail`) and every check run on all of it before anything is cut (maity-review-
    agy-007's review of #2847, P1-2; maity-review-codex-001's second review, P2): a line longer
    than the scrub reads is withheld whole, never checked in part; a line in the hub's
    credential format is withheld whole; on a pane line, the rest of the line from where a
    secret's value begins (`_PANE_VALUE`) is withheld, an assignment's as `NAME=<withheld>`, a
    flag's as `--password <secret>` (a tree line has its own rule, `diag_words`); the rest is
    scrubbed as a log line is, written as printable ASCII, then cut, so a cut never leaves a
    fragment the scrub or the hub's guard would have caught."""
    if len(text) > SCRUB_INPUT_MAX:
        return LINE_TOO_LONG
    if sign.contains_credential(text):
        return LINE_WITHHELD
    value = _PANE_VALUE.search(text) if pane else None
    if value:
        text = text[: value.end()] + (WITHHELD if value.group("assignment") else SCRUBBED)
    text = printable(scrub(text))
    if sign.contains_credential(text):
        return LINE_WITHHELD
    return text if len(text) <= DIAG_LINE_WIDTH else text[: DIAG_LINE_WIDTH - 3] + "..."


def diagnostic(
    placement: str,
    at: float,
    *,
    headline: str,
    watch_state: str,
    activity: str,
    tree: Sequence[str] | None,
    pane: Sequence[str] | None,
) -> list[tuple[float, str]]:
    """The diagnostic's lines, as the runner's notes are kept (`Notes.entries`), each starting
    with the placement's id: the headline, the watch's counts and the activity (the runner's
    own words), then the process tree (`tmux.tree`) and the pane's last lines, both from the
    agents' side, scrubbed and cut (`_diag_text`) and capped (DIAG_*); None for either: the
    runner could not read it. `log_entries` scrubs them once more on the way out."""
    head = f"{placement}: diagnostic"
    lines = [
        f"{head}: {headline}",
        f"{head}: watch: {watch_state}",
        f"{head}: activity: {activity}",
    ]
    if tree is None:
        lines.append(f"{head}: process tree: unreadable")
    else:
        shown = list(tree)[:DIAG_TREE_LINES]
        lines.append(f"{head}: process tree, {len(shown)} lines:")
        lines.extend(f"{head} tree: {_diag_text(line)}" for line in shown)
    if pane is None:
        lines.append(f"{head}: pane: unreadable")
    else:
        shown = list(pane)[-DIAG_PANE_LINES:] if DIAG_PANE_LINES else []
        lines.append(f"{head}: pane, last {len(shown)} lines:")
        lines.extend(f"{head} pane: {_diag_text(line, pane=True)}" for line in shown)
    return [(at, line) for line in lines]


def log_entries(
    placement: str, entries: Iterable[tuple[float, str]], offset: float = 0.0
) -> list[dict[str, str]]:
    """`finding.log` (§15.7) from the runner's notes, oldest first: only lines that start with
    this placement's id; a line in the hub's credential format dropped (`sign.
    contains_credential`, the check the hub client runs on every body); the rest scrubbed as
    written, then written as printable ASCII (scrub first, so a tab or a line break does not
    hide `Authorization:<tab>Bearer …` from it; Gemini A1958), cut at 1021 bytes plus `...`;
    then the oldest left out until at most 200 lines of at most 24 KiB remain. `at` is the
    line's time plus `offset`, in the wire form."""
    prefix = f"{placement}: "
    kept: list[dict[str, str]] = []
    for at, line in entries:
        if not isinstance(line, str) or not line.startswith(prefix):
            continue
        if sign.contains_credential(line):
            continue
        text = printable(scrub(line[:SCRUB_INPUT_MAX]))
        if sign.contains_credential(text):
            continue
        if len(text) > LOG_LINE_BYTES:
            text = text[:CUT_AT] + "..."
        if text:
            kept.append({"at": stamp(at + offset), "line": text})
    total = sum(len(entry["line"]) for entry in kept)
    first = 0
    while len(kept) - first > LOG_LINES_MAX or total > LOG_TOTAL_BYTES:
        total -= len(kept[first]["line"])
        first += 1
    return kept[first:]
