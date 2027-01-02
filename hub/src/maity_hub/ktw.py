"""A project's Keep the Why export, read from its repository (docs/api.md §11.3).

The repository is the one source: the root `.keep-the-why` on the default branch names
the published `state.json` (`dashboard-state:`) and the children, whose own
`.keep-the-why` files do the same, down to `MAX_DEPTH` levels and `MAX_MEMBERS` members.
The hub reads them, keeps the answer in memory for `max_age` seconds, and never stores the
export or reads `context/` itself.

Everything read is untrusted data: control characters go, strings are cut, the hub takes
no URL from an export, and a family location is followed only when it is a plain relative
directory below the file that lists it.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import math
import re
import threading
import time
import urllib.parse
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any

from pydantic import Field, TypeAdapter, ValidationError

from maity_hub import bounded, clock, errors, forge, outbound

log = logging.getLogger(__name__)

CONFIG_CAP = 64 * 1024
STATE_CAP = 2 * 1024 * 1024  # §11.3, §11.5
MAX_DEPTH = 4
MAX_MEMBERS = 32
MAX_ATTENTION = 200
IN_FLIGHT = 4
DEFAULT_MAX_AGE = 600
FAMILY_DEADLINE = 30.0  # seconds for one read of a whole family, configs and exports
LOCK_WAIT = 0.5  # seconds a request with nothing cached waits for a read in progress
FORCE_INTERVAL = 30.0
STATUSES = ("active", "open", "needs-review", "pending-confirmation", "superseded")
ATTENTION_ORDER = ("needs-review", "pending-confirmation", "open")
STATE_JSON_MAJOR = 2
MAX_AGE_MAX = 86400  # the routes' `max_age` bound (§11.3, §11.5)
# The routes' `max_age: int = Query(ge=0, le=MAX_AGE_MAX)` as FastAPI validates a query value:
# pydantic in lax mode, from the string the query carries.
_MAX_AGE = TypeAdapter(Annotated[int, Field(ge=0, le=MAX_AGE_MAX)])


def max_age_of(raw: str | None) -> int | None:
    """A query's `max_age` exactly as the routes read it (`_MAX_AGE`, the same pydantic type),
    None when absent or refused: one parser for `access.gate`, which reads the query before
    FastAPI does, and the routes (the lead, seq 187206)."""
    if raw is None:
        return None
    try:
        return _MAX_AGE.validate_python(raw)
    except ValidationError:
        return None


_OPEN = {name: re.compile(rf"<!--\s*keep-the-why:{name}\s*-->") for name in ("config", "children")}
_CLOSE = {
    name: re.compile(rf"<!--\s*/keep-the-why:{name}\s*-->") for name in ("config", "children")
}
_RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
_KEY = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")
_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")
_CONTROL = re.compile(
    "[\\x00-\\x1f\\x7f-\\x9f\\u061c\\u200b-\\u200f\\u2028-\\u202e\\u2066-\\u2069\\ufeff"
    "\\ud800-\\udfff]"  # lone surrogates: json.loads accepts them, UTF-8 cannot encode them
)


def now() -> float:
    """The monotonic clock every hold and age here is measured on (ktw_reads too)."""
    return time.monotonic()


class Busy(Exception):
    """The family is being read by another request beyond the budget, and nothing is cached."""


class NotConfigured(Exception):
    """No repository, no root `.keep-the-why`, or no `dashboard-state:` line in it."""


class RootUnavailable(Exception):
    """The root `.keep-the-why` could not be read; the whole export fails. `not_covered`
    is the reason when no source covers the repository (§11.4), `retry_at` when the
    source's budget is spent; §11.5 answers those as the probe does."""

    def __init__(self, not_covered: str | None = None, retry_at: datetime | None = None) -> None:
        super().__init__(not_covered or "forge_unavailable")
        self.not_covered = not_covered
        self.retry_at = retry_at


class MemberError(Exception):
    def __init__(self, reason: str, **details: Any) -> None:
        super().__init__(reason)
        self.reason = reason
        self.details = details


# --- untrusted strings -----------------------------------------------------------------------


def text(value: Any, limit: int) -> str | None:
    """A string from outside the hub: control, direction and zero-width characters and lone
    surrogates removed, cut at `limit` characters with `…` as the last one; None when it is
    not a string."""
    if not isinstance(value, str):
        return None
    cleaned = _CONTROL.sub("", value)
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"


# --- .keep-the-why ---------------------------------------------------------------------------


def _unquote(value: str) -> str:
    return value.strip().strip("`").strip()


def _block(source: str, name: str) -> str:
    """The text between the first `keep-the-why:<name>` marker and the closing one after it.
    Two linear searches: a non-greedy regex over the whole block is quadratic on a file of
    unclosed markers."""
    opened = _OPEN[name].search(source)
    if opened is None:
        return ""
    closed = _CLOSE[name].search(source, opened.end())
    return source[opened.end() : closed.start()] if closed else ""


def config(source: str) -> dict[str, str]:
    """The `- key: value` lines of the config block."""
    found: dict[str, str] = {}
    for line in _block(source, "config").splitlines():
        setting = _setting(line)
        if setting and setting[0] not in found:
            found[setting[0]] = _unquote(setting[1])
    return found


def children(source: str) -> list[tuple[str, str]]:
    """(name, location) of each line of the children block, in order."""
    found = []
    for line in _block(source, "children").splitlines():
        child = _child(line)
        if child:
            found.append((child[0], _unquote(child[1])))
    return found


# A list line is read in string steps, each one pass over the line, so the work grows with the
# line's length: the patterns they replace tried every split of a run of whitespace: the child's
# before its colon, which grew with the cube of the run, and the setting's after its value, with
# the square.


def _item(line: str) -> str | None:
    """What follows a list line's `-`, without the whitespace before and after it."""
    text = line.lstrip()
    return text[1:].lstrip() if text.startswith("-") else None


def _setting(line: str) -> tuple[str, str] | None:
    """(key, value) of a `- key: value` line; a key of letters, digits, `_` and `-`."""
    text = _item(line)
    if text is None:
        return None
    end = next((i for i, char in enumerate(text) if char not in _KEY), len(text))
    after = text[end:].lstrip()
    if end == 0 or not after.startswith(":"):
        return None
    return text[:end], after[1:].strip()


def _child(line: str) -> tuple[str, str] | None:
    """(name, location) of a `- name: location` line, optionally followed by ` — ` and a
    description."""
    item = line.lstrip()
    if not item.startswith("-"):
        return None
    name, colon, after = item[1:].partition(":")
    if not colon or not name:
        return None
    # A name of whitespace only is its last character, as the pattern's backtracking found it.
    name = name.strip() or name[-1]
    after = after.lstrip()
    end = next((i for i, char in enumerate(after) if char.isspace()), len(after))
    rest = after[end:].lstrip()
    if end == 0 or (rest and not (rest[:1] == "—" and rest[1:2].isspace())):
        return None
    return name, after[:end]


def child_path(parent: str, location: str) -> str | None:
    """The child's directory inside the repository, or None when the location may not be
    followed: only relative paths of plain segments, never `.`, `..`, absolute, a
    backslash or a URL."""
    if not location or "\\" in location or "://" in location or location.startswith("/"):
        return None
    segments = location.rstrip("/").split("/")
    if not all(_SEGMENT.match(s) and s not in (".", "..") for s in segments):
        return None
    return "/".join([parent, *segments]) if parent else "/".join(segments)


def state_url_valid(url: str) -> bool:
    """https, at most 2048 characters, a host name (no address literal), no user info, no
    port but 443, and nothing a viewer could be misled by: no whitespace, control, direction
    or zero-width character."""
    if len(url) > 2048 or _CONTROL.search(url) or any(c.isspace() for c in url):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname
    if parts.scheme != "https" or not host or parts.username is not None or port not in (None, 443):
        return False
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return True
    return False


def dashboard_url(state_url: str) -> str:
    """The state URL without its last path segment, query and fragment."""
    parts = urllib.parse.urlsplit(state_url)
    path = parts.path.rsplit("/", 1)[0] + "/"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", ""))


# --- the export ------------------------------------------------------------------------------


@dataclass
class Read:
    """One member's export as the hub relies on it: the counts, and only the entries that
    can reach the attention list (at most MAX_ATTENTION + 1, in attention order), so that a
    family of large exports does not stay in memory."""

    summary: dict[str, Any]
    entries: list[dict[str, Any]]
    skipped: int


def _major(version: Any) -> int | None:
    if isinstance(version, bool):
        return None
    if isinstance(version, int):
        return version
    if isinstance(version, str):
        head = version.split(".", 1)[0]
        if head.isdigit():
            return int(head)
    return None


def _generated(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    if not _RFC3339.match(value):
        return None
    try:
        clock.parse_rfc3339(value)
    except ValueError:
        return None
    return text(value, 40)


def _attention_key(entry: dict[str, Any]) -> tuple[Any, ...]:
    """Attention order inside one member: status, then file and line (§11.3)."""
    line = entry["line"] if entry["line"] is not None else 0
    return (ATTENTION_ORDER.index(entry["status"]), entry["file"] or "", line)


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def digest(data: Any, link_base: str) -> Read:
    """The parts of a parsed `state.json` the hub relies on; `MemberError` when the export
    cannot be used."""
    if not isinstance(data, dict):
        raise MemberError("shape")
    major = _major(data.get("state-json"))
    if major != STATE_JSON_MAJOR:
        raise MemberError("state_json_version", version=text(str(data.get("state-json")), 40))
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        raise MemberError("shape")
    topics: dict[str, str] = {}
    raw_topics = data.get("topics")
    for topic in raw_topics if isinstance(raw_topics, list) else []:
        if isinstance(topic, dict) and isinstance(topic.get("file"), str):
            title = text(topic.get("title"), 200)
            if title is not None:
                topics.setdefault(topic["file"], title)
    entries: list[dict[str, Any]] = []
    valid = 0
    skipped = 0
    status_counts = {s: 0 for s in STATUSES} | {"other": 0}
    for raw in raw_entries:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
            skipped += 1
            continue
        entry_id = text(raw["id"], 300) or ""
        uuid = text(raw.get("uuid"), 64)
        types = raw.get("type")
        if isinstance(types, str):
            types = [types]
        type_list = (
            [t for t in (text(v, 40) for v in types[:8]) if t] if isinstance(types, list) else []
        )
        status: str = raw["status"] if raw.get("status") in STATUSES else "other"
        status_counts[status] += 1
        valid += 1
        if status not in ATTENTION_ORDER:
            continue
        file = text(raw.get("file"), 200)
        line = raw.get("line") if _count(raw.get("line")) is not None else None
        anchor = urllib.parse.quote(uuid or entry_id, safe="")
        entries.append(
            {
                "id": entry_id,
                "uuid": uuid,
                "title": text(raw.get("title"), 200) or entry_id,
                "type": type_list,
                "status": status,
                "file": file,
                "line": line,
                "topic": topics.get(raw["file"]) if isinstance(raw.get("file"), str) else None,
                "link": f"{link_base}#entry/{anchor}",
            }
        )
    entries.sort(key=_attention_key)
    del entries[MAX_ATTENTION + 1 :]
    found_findings = data.get("findings")
    findings: dict[str, Any] = found_findings if isinstance(found_findings, dict) else {}
    summary = {
        "generated": _generated(data.get("generated")),
        "state_json": major,
        "entries": valid,
        "status": status_counts,
        "attention": sum(status_counts[s] for s in ATTENTION_ORDER),
        "findings": {
            "errors": _count(findings.get("errors")),
            "warnings": _count(findings.get("warnings")),
        },
    }
    return Read(summary, entries, skipped)


REFUSALS = {
    "address_refused": "address_refused",
    "redirect_refused": "redirect_refused",
    "timeout": "timeout",
    "too_large": "too_large",
    "url_invalid": "state_url_invalid",
    "unavailable": "unavailable",  # connection or TLS refused: the host did not answer
}


def fetch_json(url: str, cap: int) -> Any:
    """GET a published JSON file under the transport rule (§11.1) and parse it;
    `MemberError` for a refused read, a status other than 200, or a body that is no JSON."""
    try:
        answer = outbound.read(url, cap=cap, headers={"Accept": "application/json"})
    except outbound.Refused as refused:
        raise MemberError(REFUSALS.get(refused.reason, "unavailable")) from None
    if answer.status != 200:
        raise MemberError("http_status", status=answer.status)
    return parse(answer.body)


def fetch_state(url: str) -> tuple[Read, Raw]:
    """A member's `state.json`, digested (§11.3's checks: version and shape) and kept in
    RAW: the digest for §11.3, the kept file for the views (§11.5)."""
    data = fetch_json(url, STATE_CAP)
    found = digest(data, dashboard_url(url))
    return found, RAW.keep_state(url, data)


def read_state(url: str) -> Read:
    """GET a member's `state.json` under the transport rule and digest it."""
    return fetch_state(url)[0]


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _finite(number: str) -> float:
    value = float(number)
    if math.isinf(value):  # 1e400: JSON.parse reads Infinity, which JSON cannot write back
        raise ValueError("a number too large to be finite")
    return value


def _finite_int(number: str) -> int:
    if math.isinf(float(number)):  # 401 digits: JSON.parse reads Infinity as well
        raise ValueError("a number too large to be finite")
    return int(number)


def parse(body: bytes) -> Any:
    """A JSON document as a browser's JSON.parse reads it: UTF-8, no NaN or Infinity, no
    number too large to be finite; `MemberError("not_json")` otherwise. A lone surrogate in
    a string is kept; it is written back escaped (`RawStore.put`)."""
    try:
        return json.loads(
            body.decode("utf-8"),
            parse_constant=_no_constant,
            parse_float=_finite,
            parse_int=_finite_int,
        )
    except (ValueError, UnicodeDecodeError, RecursionError):  # nesting deep enough to recurse
        raise MemberError("not_json") from None


# --- the exports as published, for the views (§11.5) ----------------------------------------

RAW_BUDGET = 64 * 1024 * 1024
HELD_KEPT = 4096  # when each file was last read, for the 30 s hold after a drop


@dataclass
class Raw:
    """A file as published, written again as compact JSON, with when it was read."""

    url: str
    body: bytes
    digest: str
    at: float  # now() of the read
    observed_at: str
    bodies: str | None = None  # a lean state's `bodies` value, as published


@dataclass
class RawStore:
    """The published files the views read (§11.5), keyed by their URL: a read carries no
    credential (§11.1), so a URL's bytes are the same for every project, and which project
    may be answered with them is decided before the store is asked. At most RAW_BUDGET bytes,
    the least recently used dropped first."""

    files: OrderedDict[tuple[str, str], Raw] = field(default_factory=OrderedDict)
    size: int = 0
    guard: threading.Lock = field(default_factory=threading.Lock)
    # When each file was last read, kept apart from `files`, so that a file dropped for room
    # is not read again inside FORCE_INTERVAL (§11.5), whichever read filled it.
    read_at: OrderedDict[tuple[str, str], float] = field(default_factory=OrderedDict)

    def clear(self) -> None:
        with self.guard:
            self.files.clear()
            self.size = 0
            self.read_at.clear()

    def mark(self, kind: str, url: str) -> None:
        """Records a read of the file, made or begun now."""
        with self.guard:
            self._touch(kind, url, now())

    def _touch(self, kind: str, url: str, at: float) -> None:
        """`read_at` for the file, the newest last, at most HELD_KEPT. The caller holds `guard`."""
        self.read_at[(kind, url)] = at
        self.read_at.move_to_end((kind, url))
        while len(self.read_at) > HELD_KEPT:
            self.read_at.popitem(last=False)

    def held(self, kind: str, url: str) -> bool:
        """Whether the file was read less than FORCE_INTERVAL ago."""
        with self.guard:
            at = self.read_at.get((kind, url))
        return at is not None and now() - at < FORCE_INTERVAL

    def get(self, kind: str, url: str) -> Raw | None:
        with self.guard:
            found = self.files.get((kind, url))
            if found is not None:
                self.files.move_to_end((kind, url))
            return found

    def put(self, kind: str, url: str, data: Any, bodies: str | None = None) -> Raw:
        # ASCII with escapes: a lone surrogate, which UTF-8 cannot encode, stays `\ud800`
        body = json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode()
        raw = Raw(
            url, body, hashlib.sha256(body).hexdigest(), now(), clock.rfc3339(clock.now()), bodies
        )
        with self.guard:
            self._touch(kind, url, raw.at)
            old = self.files.pop((kind, url), None)
            if old is not None:
                self.size -= len(old.body)
            if len(body) <= RAW_BUDGET:
                self.files[(kind, url)] = raw
                self.size += len(body)
            while self.size > RAW_BUDGET and self.files:
                _key, gone = self.files.popitem(last=False)
                self.size -= len(gone.body)
        return raw

    def keep_state(self, url: str, data: Any) -> Raw:
        bodies = data.get("bodies") if isinstance(data, dict) else None
        return self.put("state", url, data, bodies if isinstance(bodies, str) else None)


RAW = RawStore()


# --- the family ------------------------------------------------------------------------------


@dataclass
class Member:
    path: str
    name: str | None
    id: str | None = None
    state_url: str | None = None
    observed_at: str | None = None
    read: Read | None = None
    error: dict[str, Any] | None = None
    parent: str | None = None  # the config block's `parent:` line, as written (§11.5)
    location: str | None = None  # a location not followed, as written (§11.5)
    # when the source's budget is there again, if its config read found it spent (§11.5 only)
    retry_at: datetime | None = None

    def view(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "id": self.id,
            "name": self.name,
            "state_url": self.state_url,
            "dashboard_url": dashboard_url(self.state_url) if self.state_url else None,
            "observed_at": self.observed_at,
            "summary": self.read.summary if self.read else None,
            "error": self.error,
        }


@dataclass
class Family:
    members: list[Member]
    truncated: bool


def _error(reason: str, **details: Any) -> dict[str, Any]:
    return {"code": "ktw_unavailable", "reason": reason, **details}


def walk(reader: forge.Forge, repository: str, deadline: float | None = None) -> Family:
    """The family's members in order, depth first, with their config read; the exports are
    read afterwards. `NotConfigured`/`RootUnavailable` for the root. A child whose config
    would be read after `deadline` (`now()`) is listed with `timeout`, not read."""
    members: list[Member] = []
    seen: set[str] = set()
    truncated = False

    def read_config(path: str) -> str | None:
        file = f"{path}/.keep-the-why" if path else ".keep-the-why"
        try:
            data = reader.file(repository, file, CONFIG_CAP)
        except forge.NotCoveredError as error:
            raise MemberError("forge_unavailable", not_covered=error.reason) from None
        except forge.ForgeUnavailableError as error:
            if error.grant_refused:  # the grant was refused: covered by no source now
                raise MemberError("forge_unavailable", not_covered="no_grant") from None
            raise MemberError("forge_unavailable", retry_at=error.retry_at) from None
        except ValueError:
            raise MemberError("too_large") from None
        return None if data is None else data.decode("utf-8", errors="replace")

    def visit(path: str, name: str | None, source: str, depth: int) -> None:
        nonlocal truncated
        settings = config(source)
        member = Member(
            path=path,
            name=name,
            id=text(settings.get("id"), 200),
            # as written: §11.5 checks a repository's name before anything is removed from it
            parent=settings.get("parent", "")[:2048] or None,
        )
        state = settings.get("dashboard-state")
        if not state:
            member.error = _error("no_state_url")
        elif not state_url_valid(state):
            member.error = _error("state_url_invalid")
        else:
            member.state_url = state
        members.append(member)
        for child_name, location in children(source):
            if len(members) >= MAX_MEMBERS:
                truncated = True
                return
            clean_name = text(child_name, 200)
            target = child_path(path, location)
            if target is None:
                shown = text(location, 200)
                if not shown or shown in seen:
                    continue  # nothing left to show, or listed already: never a second ""
                seen.add(shown)
                members.append(
                    Member(
                        path=shown,
                        name=clean_name,
                        error=_error("location_not_followed"),
                        location=location[:2048],
                    )
                )
                continue
            if target in seen:
                continue
            seen.add(target)
            if depth + 1 > MAX_DEPTH:
                truncated = True
                continue
            if deadline is not None and now() >= deadline:
                members.append(Member(path=target, name=clean_name, error=_error("timeout")))
                continue
            try:
                child_source = read_config(target)
            except MemberError as failed:
                if failed.details.get("not_covered") is not None:
                    raise RootUnavailable(
                        failed.details["not_covered"], failed.details.get("retry_at")
                    ) from None
                members.append(
                    Member(
                        path=target,
                        name=clean_name,
                        error=_error(failed.reason),
                        retry_at=failed.details.get("retry_at"),
                    )
                )
                continue
            if child_source is None:
                members.append(Member(path=target, name=clean_name, error=_error("config_missing")))
                continue
            visit(target, clean_name, child_source, depth + 1)

    try:
        root = read_config("")
    except MemberError as failed:
        raise RootUnavailable(
            failed.details.get("not_covered"), failed.details.get("retry_at")
        ) from None
    if root is None or not config(root).get("dashboard-state"):
        raise NotConfigured
    seen.add("")
    visit("", None, root, 0)
    return Family(members, truncated)


def _one_export(url: str) -> Read | dict[str, Any]:
    """A member's export, or its error. The export is foreign data: whatever goes wrong
    reading or digesting it stays with this member (§11.3)."""
    try:
        return read_state(url)
    except MemberError as failed:
        return _error(failed.reason, **failed.details)
    except Exception:
        log.warning("a Keep the Why export could not be digested", exc_info=False)
        return _error("shape")


def _read_exports(family: Family, deadline: float) -> None:
    """Every member's export, at most IN_FLIGHT at once; a member not read by `deadline`
    is `timeout`. The results are assigned here, never by the reading threads, so a read
    that finishes late changes nothing."""
    readable = [m for m in family.members if m.state_url and m.error is None]
    if not readable:
        return
    pool = ThreadPoolExecutor(max_workers=IN_FLIGHT, thread_name_prefix="maity-ktw-read")
    try:
        futures = {pool.submit(_one_export, m.state_url or ""): m for m in readable}
        for future, member in futures.items():
            try:
                found = future.result(timeout=max(deadline - now(), 0.0))
            except FutureTimeout:
                found = _error("timeout")
            if isinstance(found, Read):
                member.read = found
            else:
                member.error = found
            member.observed_at = clock.rfc3339(clock.now())
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


# --- the answer ------------------------------------------------------------------------------


def _aggregate(members: list[Member]) -> dict[str, Any]:
    reads = [m.read for m in members if m.read is not None]
    status = {s: sum(r.summary["status"][s] for r in reads) for s in (*STATUSES, "other")}
    errors = [r.summary["findings"]["errors"] for r in reads]
    warnings = [r.summary["findings"]["warnings"] for r in reads]
    return {
        "members": len(members),
        "failed": sum(1 for m in members if m.error is not None),
        "entries": sum(r.summary["entries"] for r in reads),
        "status": status,
        "attention": sum(r.summary["attention"] for r in reads),
        "findings": {
            "errors": (
                sum(e for e in errors if e is not None)
                if any(e is not None for e in errors)
                else None
            ),
            "warnings": (
                sum(w for w in warnings if w is not None)
                if any(w is not None for w in warnings)
                else None
            ),
        },
    }


def _attention(members: list[Member]) -> tuple[list[dict[str, Any]], bool]:
    found: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for order, member in enumerate(members):
        for entry in member.read.entries if member.read else []:
            status, *place = _attention_key(entry)
            found.append(((status, order, *place), {"member": member.path, **entry}))
    found.sort(key=lambda item: item[0])
    return [entry for _key, entry in found[:MAX_ATTENTION]], len(found) > MAX_ATTENTION


@dataclass
class Snapshot:
    """One read of the family, as answers and the project view need it."""

    observed_at: str
    members: list[Member]
    family_truncated: bool
    error: dict[str, Any] | None = None
    # Why the root could not be read, for §11.5 alone (never in §11.3's answers): the
    # reason no source covers it (§11.4), or when the source's budget is there again.
    not_covered: str | None = None
    retry_at: datetime | None = None

    def answer(self, member: str | None = None, fresh: bool = True) -> dict[str, Any]:
        members = self.members
        if member is not None:
            members = [m for m in self.members if m.path == member]
        attention, truncated = _attention(members)
        return {
            "observed_at": self.observed_at,
            "fresh": fresh,
            "summary": _aggregate(members),
            "members": [m.view() for m in members],
            "attention": attention,
            "family_truncated": self.family_truncated,
            "truncated": truncated,
            "skipped": sum(m.read.skipped for m in members if m.read),
            "error": self.error,
        }

    def export(self) -> dict[str, Any]:
        """The project view's `keep_the_why_export` (§6.1)."""
        return {
            "observed_at": self.observed_at,
            "summary": _aggregate(self.members),
            "members": [m.view() for m in self.members],
            "family_truncated": self.family_truncated,
            "error": self.error,
        }


# --- the cache -------------------------------------------------------------------------------


@dataclass
class _Entry:
    snapshot: Snapshot | None  # None: the project is not configured
    at: float  # now() of the read
    repository_url: str | None
    # Read through a link on a forge organisation: answered only until that link's grant ends,
    # 10 minutes after its last successful owner check (§11.4; review A2574 P2-3).
    until: datetime | None = None
    # False: answered to the request that read it, never stored for another nor counted as
    # the project's last read (a read whose source stopped serving during it: A2592)
    keep: bool = True
    # The grant the family was read through ("app", "owner_token"), None without one: a
    # reader that no longer holds a grant answers none of what a grant read (section 11.3).
    granted: str | None = None
    # Every part of the family kept, the members' last good reads included, was read through
    # the GitHub App: adding a first personal token leaves it.
    app_only: bool = False

    def live(self) -> bool:
        """Whether the entry may still be answered: not past the grant it was read with."""
        return self.until is None or clock.now() < self.until


# The projects whose answers are kept, the newest read first; an older one is read anew
# on its next view (a member's last good read goes with it).
PROJECTS_KEPT = 256


@dataclass
class Refresh:
    """When a project's family is read, decided once for every cache that shares it (`Cache.link`:
    `ktw_reads.OUTSIDE_CACHE` beside `CACHE`): one lock per project, the requests using it, and
    the project's last read (its repository and when). The answers stay each cache's own."""

    guard: threading.Lock = field(default_factory=threading.Lock)
    locks: dict[str, threading.Lock] = field(default_factory=dict)
    # Requests between taking a project's lock and leaving `get`: such a project is never
    # dropped, so a read in progress keeps its last good reads and its lock.
    users: dict[str, int] = field(default_factory=dict)
    last_read: OrderedDict[str, tuple[str | None, float]] = field(default_factory=OrderedDict)
    # project id -> how often `Cache.forget` ran for it while a request used it: a read that
    # started before a `forget` stores nothing after it (review A2586). Kept only while the
    # project has users, so it stays as small as `users`.
    forgotten: dict[str, int] = field(default_factory=dict)
    # First personal tokens added while a request used the project, and the projects whose
    # read under way holds only what the GitHub App read.
    first_tokens: dict[str, int] = field(default_factory=dict)
    app_reading: set[str] = field(default_factory=set)


class _Generation(tuple[int, int]):
    """What Cache._generation gives a read, with the first personal tokens added before it
    began. Equality is that of the two counts, as for any tuple."""

    first_tokens: int = 0


@dataclass
class Cache:
    """The answers per project, in memory; the last good read of each member until the hub
    restarts. One read of a project's family at a time, across the caches that share `refresh`."""

    entries: OrderedDict[str, _Entry] = field(default_factory=OrderedDict)
    # (project, repository, member path): a repository's read never stands in for another's
    last_good: dict[tuple[str, str, str], tuple[Read, str | None]] = field(default_factory=dict)
    guard: threading.Lock = field(default_factory=threading.Lock)
    # The refresh decision, shared with a linked cache (`link`): a read in either holds a forced
    # read in both for FORCE_INTERVAL, so the rate is one per project across both.
    refresh: Refresh = field(default_factory=Refresh, repr=False, compare=False)
    # Whether a read asks `Forge.for_project` for the project's source (§11.4). False for a
    # cache whose reader is never a project's (`ktw_reads.OUTSIDE_CACHE`): choosing a source
    # may write the project's and the grants' state, which an outsider's read must not.
    bind: bool = True
    # Called with (reader, project id, repository) just before a family read, after the
    # source is chosen: `ktw_reads.OUTSIDE_CACHE` asks the forge live there, and an exception
    # leaves the read unmade and nothing stored.
    before_read: Callable[[forge.Forge, str, str], None] | None = field(
        default=None, repr=False, compare=False
    )
    # how often `forget_all` (or `clear`) ran: with `Refresh.forgotten`, a read's generation
    forgotten_all: int = 0

    @property
    def locks(self) -> dict[str, threading.Lock]:
        return self.refresh.locks

    @property
    def users(self) -> dict[str, int]:
        return self.refresh.users

    def link(self, other: Cache) -> None:
        """`other` shares this cache's refresh decision, per project (one lock, one last read)."""
        other.refresh = self.refresh

    def clear(self) -> None:
        with self.guard:
            self.forgotten_all += 1
            self.entries.clear()
            self.last_good.clear()
        with self.refresh.guard:
            self.refresh.locks.clear()
            self.refresh.users.clear()
            self.refresh.last_read.clear()
            self.refresh.forgotten.clear()
            self.refresh.first_tokens.clear()
            self.refresh.app_reading.clear()

    def forget_all(self) -> None:
        """`forget` for every project; the locks stay, as requests may hold them."""
        with self.guard:
            self.forgotten_all += 1
            self.entries.clear()
            self.last_good.clear()

    def forget(self, project_id: str) -> None:
        """The repository or the grants changed: no answer read before may stand after, so
        the answers and the last good reads go even while a request uses the project; only
        its lock stays then, and a read in progress stores nothing of what it read (its
        generation changed: review A2586). Every replica runs this on the notice
        (`wakeups.forgotten`), so the generation holds on each."""
        with self.guard:
            self.entries.pop(project_id, None)
            self._drop_reads(project_id)
            with self.refresh.guard:
                if self.refresh.users.get(project_id, 0) == 0:
                    self.refresh.locks.pop(project_id, None)
                else:
                    forgotten = self.refresh.forgotten
                    forgotten[project_id] = forgotten.get(project_id, 0) + 1

    def forget_except_app(self, project_id: str) -> None:
        """A first personal token was added: keep a live family read through the App alone,
        and a read under way that reads through the App alone; forget everything else of the
        project, which may rest on a grant that went without this process hearing of it."""
        with self.guard:
            kept = self.entries.get(project_id)
            if not (kept is not None and kept.granted == "app" and kept.app_only and kept.live()):
                self.entries.pop(project_id, None)
                self._drop_reads(project_id)
            with self.refresh.guard:
                if self.refresh.users.get(project_id, 0) == 0:
                    if project_id not in self.entries:
                        self.refresh.locks.pop(project_id, None)
                else:
                    first = self.refresh.first_tokens
                    first[project_id] = first.get(project_id, 0) + 1
                    if project_id not in self.refresh.app_reading:
                        forgotten = self.refresh.forgotten
                        forgotten[project_id] = forgotten.get(project_id, 0) + 1

    def _generation(self, project_id: str) -> tuple[int, int]:
        """What `forget` and `forget_all` changed so far for the project. The caller holds
        `guard`, as they do while they change it."""
        with self.refresh.guard:
            generation = _Generation(
                (self.forgotten_all, self.refresh.forgotten.get(project_id, 0))
            )
            generation.first_tokens = self.refresh.first_tokens.get(project_id, 0)
            return generation

    def _drop(self, project_id: str) -> None:
        """Dropped for room: the project's last good reads and its lock, unless a request
        uses it now. The caller holds `guard` (then `refresh.guard`, never the other order)."""
        with self.refresh.guard:
            if self.refresh.users.get(project_id, 0) > 0:
                return
            self.refresh.locks.pop(project_id, None)
        self._drop_reads(project_id)

    def _drop_reads(self, project_id: str) -> None:
        for key in [k for k in self.last_good if k[0] == project_id]:
            del self.last_good[key]

    def cached(self, project_id: str) -> _Entry | None:
        with self.guard:
            return self.entries.get(project_id)

    def _read_lately(self, project_id: str, repository_url: str | None) -> bool:
        """Whether this project's repository was read less than FORCE_INTERVAL ago, by this
        cache or one sharing its `refresh`, forced or not: the last forge read of the family."""
        with self.refresh.guard:
            last = self.refresh.last_read.get(project_id)
        return last is not None and last[0] == repository_url and now() - last[1] < FORCE_INTERVAL

    def _mark_read(self, project_id: str, repository_url: str | None, at: float) -> None:
        with self.refresh.guard:
            bounded.put(self.refresh.last_read, project_id, (repository_url, at), 2 * PROJECTS_KEPT)

    def _lock(self, project_id: str) -> threading.Lock:
        with self.refresh.guard:
            return self.refresh.locks.setdefault(project_id, threading.Lock())

    def _enter(self, project_id: str) -> threading.Lock:
        """The project's shared lock, the request counted as its user first, until `_leave`."""
        with self.refresh.guard:
            self.refresh.users[project_id] = self.refresh.users.get(project_id, 0) + 1
        return self._lock(project_id)

    def _leave(self, project_id: str) -> None:
        """The request is done with the project. The last one out takes the project's lock
        along while this cache holds no entry for it (a read that raised on a cold cache), as
        `_drop` does for a dropped entry: no lock outlives every use of a project (zxjn,
        A1830)."""
        with self.guard:
            kept = project_id in self.entries
        with self.refresh.guard:
            left = self.refresh.users.get(project_id, 1) - 1
            if left > 0:
                self.refresh.users[project_id] = left
            else:
                self.refresh.users.pop(project_id, None)
                self.refresh.forgotten.pop(project_id, None)  # no read left to compare it
                self.refresh.first_tokens.pop(project_id, None)
                self.refresh.app_reading.discard(project_id)
                if not kept:
                    self.refresh.locks.pop(project_id, None)

    def get(
        self,
        reader: forge.Forge,
        project_id: str,
        repository_url: str | None,
        max_age: int = DEFAULT_MAX_AGE,
    ) -> tuple[_Entry, bool]:
        """(entry, fresh): a cached answer younger than `max(max_age, FORCE_INTERVAL)`, else a
        new read, decided under the project's lock that the caches sharing `refresh` share.
        Always read: a cold cache (no entry of its own for this repository: another cache's
        answer is never served here) and an ordinary refresh (`max_age` at least
        FORCE_INTERVAL, the entry older than it). A forced read (`max_age` below
        FORCE_INTERVAL, i.e. `0`) on an own entry younger than DEFAULT_MAX_AGE is made only
        when no cache sharing `refresh` read the project's repository in the last
        FORCE_INTERVAL; otherwise this cache's own entry is served as it is (the lead's
        rulings, seq 186740: one forced forge read per project per 30 s; seq 187034: on an
        entry past DEFAULT_MAX_AGE a forced read refreshes whatever the other cache did, so
        neither cache starves the other).

        While another request reads the family, the cached answer is served at once, and a
        request with nothing cached waits at most LOCK_WAIT before `Busy`, then serves what
        that read stored: a waiter holds a request thread, and a family read may take
        FAMILY_DEADLINE."""
        current = self.cached(project_id)
        lock = self._enter(project_id)
        try:
            usable = (
                current is not None and current.repository_url == repository_url and current.live()
            )
            if not (lock.acquire(blocking=False) if usable else lock.acquire(timeout=LOCK_WAIT)):
                if current is not None and usable:
                    return current, False
                raise Busy
            try:
                entry = self.cached(project_id)
                # past the grant it was read with, an entry is read anew, never answered
                own = entry is not None and entry.repository_url == repository_url and entry.live()
                if own and entry is not None:
                    age = now() - entry.at
                    if age < max(max_age, FORCE_INTERVAL):
                        return entry, False
                    forced = max_age < FORCE_INTERVAL
                    if (
                        forced
                        and age < DEFAULT_MAX_AGE
                        and self._read_lately(project_id, repository_url)
                    ):
                        return entry, False
                with self.guard:
                    generation = self._generation(project_id)
                entry = self._read(reader, project_id, repository_url, entry, generation)
                if not entry.live():
                    # The deadline it was read under (a link's grant, or the installation that
                    # stood in for the lookup) came during the read, whichever the source
                    # (a personal link has no callback to ask): none of what it read is kept
                    # or answered. It is a forge that did not answer in time, on every view
                    # and to every reader: no reason of an organisation's link, which the
                    # §11.5 views would answer by reader as `probe_not_configured`.
                    with self.guard:
                        self._drop_reads(project_id)
                    entry = _Entry(
                        Snapshot(
                            clock.rfc3339(clock.now()),
                            [],
                            False,
                            _error("forge_unavailable"),
                            None,
                        ),
                        entry.at,
                        repository_url,
                        keep=False,
                    )
                with self.guard:
                    if not entry.keep or self._generation(project_id) != generation:
                        # forgotten while it read (an org link unlinked or replaced, the
                        # repository changed), or its source stopped serving during it: its
                        # own request gets it, as it was read for it, but nothing is kept
                        # for another and it counts as no read (reviews A2586, A2592)
                        self._drop_reads(project_id)
                        return entry, True
                    in_use = self.refresh.users.get
                    for gone in bounded.put(
                        self.entries, project_id, entry, PROJECTS_KEPT, lambda p: in_use(p, 0) > 0
                    ):
                        self._drop(gone)
                self._mark_read(project_id, repository_url, entry.at)
                return entry, True
            finally:
                lock.release()
        finally:
            self._leave(project_id)

    def _read(
        self,
        reader: forge.Forge,
        project_id: str,
        repository_url: str | None,
        last: _Entry | None,
        generation: tuple[int, int],
    ) -> _Entry:
        """The family as it reads now. A member's last good read is kept only while the
        project's `generation` is the one the read started with (`get`)."""
        read_at = now()
        observed = clock.rfc3339(clock.now())
        with self.refresh.guard:
            self.refresh.app_reading.discard(project_id)
        if forge.kind_of(repository_url) != "github" or repository_url is None:
            return _Entry(None, read_at, repository_url)
        repository = forge.repository_of(repository_url)
        deadline = now() + FAMILY_DEADLINE
        if self.bind:
            reader = reader.for_project(project_id)  # the source that covers it (§11.4)
        if self.before_read is not None:
            self.before_read(reader, project_id, repository)  # raises: nothing read or stored
        until = reader.serves_until
        granted = reader.granted if self.bind else None
        with self.guard:
            previous_data = (
                last is not None and last.snapshot is not None and bool(last.snapshot.members)
            )
            other_data = (last is None or not last.app_only) and (
                previous_data or any(key[0] == project_id for key in self.last_good)
            )
            app_only = granted == "app" and not other_data
            with self.refresh.guard:
                if self.refresh.users.get(project_id, 0):
                    if app_only:
                        self.refresh.app_reading.add(project_id)
                    elif isinstance(
                        generation, _Generation
                    ) and generation.first_tokens != self.refresh.first_tokens.get(project_id, 0):
                        # A first personal token was added before this read knew its source.
                        forgotten = self.refresh.forgotten
                        forgotten[project_id] = forgotten.get(project_id, 0) + 1
        try:
            family = walk(reader, repository, deadline)
        except NotConfigured:
            with self.guard:  # nothing of an earlier family stands behind "not configured"
                self._drop_reads(project_id)
            return _Entry(None, read_at, repository_url)
        except RootUnavailable as failed:
            previous = last.snapshot if last and last.repository_url == repository_url else None
            if (
                previous is not None
                and last is not None
                and last.granted is not None
                and granted is None
                and not reader.choice_unanswered
            ):
                # Read through a grant, and no grant reads the repository now (the grant was
                # revoked, perhaps where this replica did not hear of it): none of it is kept.
                previous = None
                with self.guard:
                    self._drop_reads(project_id)
            if failed.not_covered is not None or (last is not None and not last.live()):
                # No source covers the repository now, or the last read was made through a
                # grant that has ended: none of it is kept, the members' last good reads
                # included (review A2574 P2-3).
                previous = None
                with self.guard:
                    self._drop_reads(project_id)
            error = _error("forge_unavailable")
            if previous is None:
                return _Entry(
                    Snapshot(observed, [], False, error, failed.not_covered, failed.retry_at),
                    read_at,
                    repository_url,
                )
            kept = Snapshot(
                previous.observed_at,
                previous.members,
                previous.family_truncated,
                error,
                failed.not_covered,
                failed.retry_at,
            )
            # what was kept is answered no longer than the grant it was read with
            return _Entry(
                kept,
                read_at,
                repository_url,
                last.until if last else None,
                granted=last.granted if last else None,
                app_only=bool(last and last.app_only),
            )
        if last is not None and (
            not last.live()
            or (last.granted is not None and granted is None and not reader.choice_unanswered)
        ):
            with self.guard:  # read through a grant that has ended: no member falls back on it
                self._drop_reads(project_id)
        _read_exports(family, deadline)
        if reader.still_serves is not None and not reader.still_serves():
            # Read through a link on a forge organisation that was unlinked, replaced or
            # stopped serving during the read: none of it is kept or answered (A2585 P2-1).
            # Nor is this answer kept: the next request chooses its source anew (A2592).
            with self.guard:
                self._drop_reads(project_id)
            error = _error("forge_unavailable")
            snapshot = Snapshot(observed, [], False, error, errors.ORG_UNANSWERED)
            return _Entry(snapshot, read_at, repository_url, keep=False)
        for member in family.members:
            if (member.error or {}).get("reason") == "location_not_followed":
                continue  # its path is location text, never read: no last good read
            key = (project_id, repository, member.path)
            with self.guard:  # another project's eviction may walk `last_good` meanwhile
                if self._generation(project_id) != generation:
                    continue  # forgotten while it read: `get` keeps none of it (A2586)
                if member.read is not None:
                    self.last_good[key] = (member.read, member.observed_at)
                elif member.error is not None and key in self.last_good:
                    member.read, _at = self.last_good[key]
        snapshot = Snapshot(observed, family.members, family.truncated)
        return _Entry(snapshot, read_at, repository_url, until, granted=granted, app_only=app_only)


CACHE = Cache()


# --- for the project view: never a read in the request ---------------------------------------

_background = ThreadPoolExecutor(max_workers=2, thread_name_prefix="maity-ktw")
_pending: set[str] = set()
_pending_lock = threading.Lock()


def export_for_view(
    reader: forge.Forge,
    project_id: str,
    repository_url: str | None,
    schedule: Callable[[Callable[[], None]], None] | None = None,
) -> dict[str, Any] | None:
    """The cached export, or None; a missing or stale one is refreshed in the background so
    that building the view never waits on a read."""
    entry = CACHE.cached(project_id)
    stale = (
        entry is None
        or entry.repository_url != repository_url
        or now() - entry.at >= DEFAULT_MAX_AGE
        or not entry.live()
    )
    if stale and forge.kind_of(repository_url) == "github":
        _refresh_later(reader, project_id, repository_url, schedule)
    if entry is None or entry.snapshot is None or entry.repository_url != repository_url:
        return None
    if not entry.live():
        return None  # read through a link whose grant has ended (§11.4; review A2574 P2-3)
    return entry.snapshot.export()


def _refresh_in_background(
    reader: forge.Forge,
    project_id: str,
    repository_url: str | None,
    schedule: Callable[[Callable[[], None]], None] | None,
) -> None:
    """One background read per project at a time, on a small pool."""
    with _pending_lock:
        if project_id in _pending:
            return
        _pending.add(project_id)

    def run() -> None:
        try:
            CACHE.get(reader, project_id, repository_url)
        except (Busy, forge.ForgeUnavailableError):
            pass  # expected: another read holds the family, or the forge did not answer
        except Exception:  # a bug in walk or digest: the cache stays as it was, the log says why
            log.warning("a background Keep the Why read failed", exc_info=True)
        finally:
            with _pending_lock:
                _pending.discard(project_id)

    if schedule is not None:
        schedule(run)
    else:
        _background.submit(run)


# What a view calls; tests replace it so that no read outlives a test.
_refresh_later = _refresh_in_background
