"""`maity-runner install` and `uninstall`: the runner as a systemd system service.

`install` does the steps the shipped unit's header lists, as root: the `maity-runner`
system user and its directories, `/etc/maity-runner/runner.toml`, the unit with the path of
the `maity-runner` that runs this command, pairing as that user, `systemctl enable`, and
`maity-runner check`. Every call that touches the system goes through `Host`, so the tests run
without root or systemd (cli/context/runner.md). A unit of install's own from before the runner
was its own package (it starts `maity runner serve`) is rewritten without --force; one someone
edited is refused with the manual step (`presplit_unit`). The configuration is never touched
for it.

The paths are fixed: other paths are the manual steps of `maity-runner unit`; the workspaces
a kept configuration names are the service user's and not checked. Root refuses what someone
else may have set up and puts only modes right. Every directory on the way to a file it writes
or removes must be a real directory of root's that nobody else can write, opened from `/` one
component at a time without following a link, and root's files there regular files of root's
that nobody else can write, checked on the descriptor they are read from; the service user's
directories must be real directories of that user's. Whatever is not as install would have
made it stops the command before any change; a mode that only differs is set back.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tomllib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from maity import hub, state
from maity.stamp import stamp

from . import config

SERVICE = "maity-runner"
USER = "maity-runner"
HOME = Path("/var/lib/maity-runner")
STATE_DIR = HOME / "state"
WORKSPACES = HOME / "workspaces"
CONFIG = Path("/etc/maity-runner/runner.toml")
UNIT_PATH = Path(f"/etc/systemd/system/{SERVICE}.service")
UNIT = f"{SERVICE}.service"
# Root's record that install made the account: outside the account's home, so neither the
# account nor anything running as it can write it. The account's comment is only a label.
RECORD = Path("/var/lib/maity-runner-install.json")
COMMENT = "Maity runner"
# What the shipped unit starts; install replaces it with the interpreter that runs this command.
SHIPPED_EXEC = "ExecStart=/usr/local/bin/maity-runner serve --config /etc/maity-runner/runner.toml"
# The two ExecStart lines a unit of install's had before the runner was its own package: the
# shipped one, and the one install wrote (`"<python>" "-I" "-m" "maity" "runner" "serve" …`).
PRESPLIT_EXEC = re.compile(
    r"^ExecStart=(?:/usr/local/bin/maity runner serve --config /etc/maity-runner/runner\.toml"
    r'|"[^"\n]*" "-I" "-m" "maity" "runner" "serve" "--config" "/etc/maity-runner/runner\.toml")$'
)
# The command of an unquoted ExecStart, in its command position: systemd's prefix characters,
# an executable (no space) whose whole name is `maity` (`maity`, or a path ending in `/maity`;
# not `company-maity`), then the words `runner serve`. Only that is swapped for the refusal's
# suggestion; the same words in an argument (a path) stay as they are, and any other command
# gets the guidance without an example.
PRESPLIT_COMMAND = re.compile(r"^(ExecStart=[-@:+!]*(?:[^\s\"']*/)?maity) runner serve(?=\s|$)")
# Any ExecStart that starts `maity runner serve`, install's or not.
PRESPLIT_ANY = re.compile(r'^ExecStart=.*\bmaity"? +"?runner"? +"?serve\b', re.M)


def _dir_flags() -> int:
    """A directory, opened without following a link. POSIX only, like everything that calls
    it: maity_runner.cli loads this module on Windows before its refusal, and Windows has
    neither flag."""
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class Refused(Exception):
    """Refused before anything changed, or at a step that cannot go on (exit 2)."""


@dataclass(frozen=True)
class User:
    uid: int
    gid: int
    home: str
    gecos: str


@dataclass
class Host:
    """The system calls behind install and uninstall. `root` prefixes every absolute path,
    so the tests write below a temporary directory."""

    root: Path = Path("/")

    def path(self, absolute: Path) -> Path:
        return self.root / absolute.relative_to("/")

    def platform(self) -> str:
        return sys.platform

    def euid(self) -> int:
        return os.geteuid()

    def root_uid(self) -> int:
        """Who must own the directories install writes files into."""
        return 0

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    def systemd_running(self) -> bool:
        return self.path(Path("/run/systemd/system")).is_dir()

    def user(self, name: str) -> User | None:
        import pwd  # POSIX only: maity_runner.cli loads this module before its Windows refusal

        try:
            entry = pwd.getpwnam(name)
        except KeyError:
            return None
        return User(entry.pw_uid, entry.pw_gid, entry.pw_dir, entry.pw_gecos)

    def fchown(self, fd: int, uid: int, gid: int) -> None:
        os.fchown(fd, uid, gid)

    def run(self, argv: Sequence[str], stdin: str | None = None) -> int:
        """Runs `argv`; its output goes to the terminal, as the person would see it."""
        return subprocess.run(list(argv), input=stdin, text=True, check=False).returncode

    def runner(self) -> list[str]:
        """The `maity-runner` that runs this command: its interpreter, isolated from the cwd.
        A pipx install is not in /usr/local/bin, where the shipped unit looks."""
        return [sys.executable, "-I", "-m", "maity_runner"]


def _as_runner(host: Host, argv: Sequence[str]) -> list[str]:
    """`maity-runner argv` as the service user, with its own HOME."""
    return ["runuser", "-u", USER, "--", "env", f"HOME={HOME}", *host.runner(), *argv]


def toml_str(text: str) -> str:
    """A TOML basic string. Not `json.dumps`: it writes a character outside the BMP as a
    surrogate pair, which TOML refuses. `runner pair`'s starter configuration takes it too."""
    out = []
    for ch in text:
        if ch in ('"', "\\"):
            out.append("\\" + ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def starter_config(url: str) -> str:
    return (
        "# Written by `maity-runner install`. Add [limits] and at least one [harness.<id>],\n"
        "# then `sudo systemctl restart maity-runner`, log the tools and the forge in as\n"
        "# maity-runner, and check it:\n"
        f"# {CHECK_AS_RUNNER}\n"
        "# (every default: the same with --explain).\n"
        "[hub]\n"
        f"url = {toml_str(url)}\n"
        f"state_dir = {toml_str(str(STATE_DIR))}\n"
        "\n"
        "[backend.local]\n"
        f"workspaces = {toml_str(str(WORKSPACES))}\n"
    )


def _systemd_word(word: str) -> str:
    """One `ExecStart=` argument, quoted for systemd: `\\` and `"` escaped, `%` (specifiers)
    and `$` (variables) doubled. A control character could end the line and add directives."""
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in word):
        raise Refused(f"{word!r} has a control character; it cannot go into a unit")
    escaped = word.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + escaped.replace("%", "%%").replace("$", "$$") + '"'


def unit_text(host: Host) -> str:
    shipped = resources.files("maity_runner").joinpath(UNIT).read_text(encoding="utf-8")
    if SHIPPED_EXEC not in shipped:  # the shipped unit changed without this module
        raise Refused("the shipped unit has no ExecStart line this version can rewrite")
    words = [*host.runner(), "serve", "--config", str(CONFIG)]
    return shipped.replace(SHIPPED_EXEC, "ExecStart=" + " ".join(map(_systemd_word, words)))


def _directives(text: str) -> list[str]:
    """A unit's lines that systemd reads: no comment, no blank line, the ExecStart left out."""
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip()
        and not line.lstrip().startswith(("#", ";"))
        and not line.startswith("ExecStart=")
    ]


def presplit_unit(current: str | None, unit: str, force: bool = False) -> bool:
    """Whether the unit at UNIT_PATH (`current`) is install's own from before the runner was its
    own package: its ExecStart one of PRESPLIT_EXEC's and every other directive as the unit
    install writes now (`unit`), comments aside. Install then rewrites the unit and never writes
    the configuration, with --force or without (A2981). False when there is none, or it starts no
    `maity runner serve`. A unit that starts `maity runner serve` but is not install's own
    (another ExecStart, a directive changed by hand) is refused with the manual step, since
    install never guesses at a unit someone edited; with --force it is False, and --force
    rewrites the unit and the configuration as it always did."""
    if current is None or not PRESPLIT_ANY.search(current):
        return False
    execs = [line for line in current.splitlines() if line.startswith("ExecStart=")]
    if (
        len(execs) == 1
        and PRESPLIT_EXEC.match(execs[0])
        and (_directives(current) == _directives(unit))
    ):
        return True
    if force:
        return False
    # The unit's own line with only the command swapped: its paths and arguments are its
    # owner's (a hand-made unit may name another configuration, or none), never install's.
    swapped = [
        PRESPLIT_COMMAND.sub(r"\1-runner serve", line, count=1)
        for line in execs
        if PRESPLIT_COMMAND.search(line)
    ]
    example = (
        f", here `{swapped[0]}` when maity-runner is installed beside that maity"
        if len(swapped) == 1
        else ""
    )
    raise Refused(
        f"{UNIT_PATH} starts `maity runner serve`, which moved to the maity-runner package, and "
        "it is not the unit install wrote, so install leaves it alone; nothing was changed. In "
        "its ExecStart, replace `maity runner serve` with `maity-runner serve` and keep your "
        f"arguments{example}; then `systemctl daemon-reload` and `systemctl restart {SERVICE}`"
    )


def _say(text: str) -> None:
    print(text, file=sys.stderr)


# Paths: a directory chain of root's from `/`, and the entries at its end.


@contextmanager
def _root_dir(host: Host, absolute: Path, create: bool) -> Iterator[int | None]:
    """A descriptor of `absolute`, opened from `/` one component at a time without following
    a link. Every component must be a directory of root's that group and others cannot write,
    so nobody else can rename or swap anything on the way. A missing one is made (0755) when
    `create`, else the descriptor is `None`. `/etc/maity-runner` is install's own and always
    0755, whatever root's umask made it, so the service user can read its configuration."""
    fd = os.open(host.root, os.O_RDONLY | os.O_DIRECTORY)
    shown = Path("/")
    try:
        for part in absolute.relative_to("/").parts:
            shown /= part
            made = False
            if create:
                try:
                    os.mkdir(part, 0o755, dir_fd=fd)
                    made = True
                except FileExistsError:
                    made = False
            try:
                below = os.open(part, _dir_flags(), dir_fd=fd)
            except FileNotFoundError:
                os.close(fd)
                fd = -1
                yield None
                return
            except OSError:
                raise Refused(
                    f"{shown} is a link or not a directory; nothing was changed"
                ) from None
            os.close(fd)
            fd = below
            st = os.fstat(fd)
            if st.st_uid != host.root_uid():
                raise Refused(f"{shown} is not a directory of root's; nothing was changed")
            if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and not made:
                raise Refused(f"{shown} is writable by group or others; nothing was changed")
            if create and (made or shown == CONFIG.parent):
                os.fchmod(fd, 0o755)
        yield fd
    finally:
        if fd >= 0:
            os.close(fd)


def _entry(fd: int | None, name: str) -> os.stat_result | None:
    if fd is None:
        return None
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _check_root_file(host: Host, st: os.stat_result, absolute: Path) -> None:
    """A file install trusts: a regular file of root's that group and others cannot write.
    A writable one may have been rewritten by anyone, the service user included."""
    if not stat.S_ISREG(st.st_mode) or st.st_uid != host.root_uid():
        raise Refused(f"{absolute} is not a regular file of root's; nothing was changed")
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise Refused(f"{absolute} is writable by group or others; nothing was changed")


def _root_file(host: Host, absolute: Path) -> bool:
    """Whether `absolute` exists; refused unless it is a file install trusts below a chain
    of root's."""
    with _root_dir(host, absolute.parent, create=False) as fd:
        st = _entry(fd, absolute.name)
    if st is None:
        return False
    _check_root_file(host, st, absolute)
    return True


def _read_root(host: Host, absolute: Path) -> str | None:
    """The text of a file install trusts, or `None` when there is none. Opened through its
    directory's descriptor without following a link or waiting on a pipe, and checked on the
    opened file itself, so what is read is what was checked."""
    with _root_dir(host, absolute.parent, create=False) as fd:
        if fd is None:
            return None
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            opened = os.open(absolute.name, flags, dir_fd=fd)
        except FileNotFoundError:
            return None
        except OSError:
            raise Refused(f"{absolute} is a link or cannot be read; nothing was changed") from None
        with os.fdopen(opened, encoding="utf-8") as f:
            _check_root_file(host, os.fstat(f.fileno()), absolute)
            try:
                return f.read()
            except UnicodeDecodeError:
                return ""


def _write(host: Host, absolute: Path, text: str, force: bool) -> None:
    """Writes a root-owned file (0644) through its directory's descriptor: a temporary file
    made there, renamed over the name. An existing different one is kept unless `force`."""
    with _root_dir(host, absolute.parent, create=True) as fd:
        if fd is None:  # checked above; gone since
            raise Refused("a directory install checked has gone; nothing more was changed")
        st = _entry(fd, absolute.name)
        if st is not None:
            current = _read_root(host, absolute)
            same = current == text
            if same and stat.S_IMODE(st.st_mode) == 0o644:
                _say(f"ok     {absolute}")
                return
            if not same and not force:
                _say(f"kept   {absolute} (it differs; --force rewrites it)")
                return
        temporary = f".{absolute.name}.{secrets.token_hex(6)}"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        try:
            with os.fdopen(os.open(temporary, flags, 0o644, dir_fd=fd), "w") as handle:
                os.fchmod(handle.fileno(), 0o644)
                handle.write(text)
            os.replace(temporary, absolute.name, src_dir_fd=fd, dst_dir_fd=fd)
        except BaseException:
            try:
                os.unlink(temporary, dir_fd=fd)
            except FileNotFoundError:
                pass
            raise
    _say(f"wrote  {absolute}")


def _remove(host: Host, absolute: Path, tree: bool) -> None:
    """Removes a regular file of root's, or (`tree`) the directory `absolute`, through the
    descriptor of its parent; a tree is removed without following a link below it."""
    with _root_dir(host, absolute.parent, create=False) as fd:
        st = _entry(fd, absolute.name)
        if fd is None or st is None:
            return
        if tree and stat.S_ISDIR(st.st_mode):
            shutil.rmtree(absolute.name, dir_fd=fd)
        elif not tree and stat.S_ISREG(st.st_mode):
            os.unlink(absolute.name, dir_fd=fd)
        else:
            raise Refused(f"{absolute} is not what install made; nothing more was removed")
    _say(f"removed {absolute}")


# The service user: its account, root's record of it, its directories.


def _ours(host: Host, user: User) -> bool:
    """Made by install: root's record names this account's uid and home."""
    text = _read_root(host, RECORD)
    if text is None:
        return False
    try:
        record = json.loads(text)
    except ValueError:
        return False
    return (
        isinstance(record, dict)
        and record.get("user") == USER
        and record.get("uid") == user.uid
        and record.get("home") == str(HOME) == user.home
    )


def _check_user(host: Host) -> User | None:
    """The account and its directories as install would have made them, or no account and
    no home; refused otherwise. Changes nothing."""
    user = host.user(USER)
    with _root_dir(host, HOME.parent, create=False) as parent:
        home = _entry(parent, HOME.name)
        if user is None:
            if home is not None:
                raise Refused(f"{HOME} exists, but the user {USER} does not; move it away first")
            return None
        if not _ours(host, user):
            raise Refused(
                f"a user {USER} exists that install did not make (no record in {RECORD}); "
                "remove or rename it first, install does not take over an account"
            )
        _check_dirs(host, parent, home, user.uid)
    return user


def _check_dirs(
    host: Host, parent: int | None, home: os.stat_result | None, uid: int, closed: bool = False
) -> None:
    """The home, and the state and workspaces in it, as install made them for `uid`; refused
    otherwise. `closed` also refuses one that group or others can write: nothing sets its mode
    back on the way to removing it."""
    if home is None:
        return
    _their_dir(host, home, HOME, uid, closed)
    if parent is None:  # checked above; gone since
        raise Refused("a directory install checked has gone; nothing more was changed")
    fd = os.open(HOME.name, _dir_flags(), dir_fd=parent)
    try:
        for below in (STATE_DIR, WORKSPACES):
            st = _entry(fd, below.name)
            if st is not None:
                _their_dir(host, st, below, uid, closed)
    finally:
        os.close(fd)


def _their_dir(host: Host, st: os.stat_result, shown: Path, uid: int, closed: bool = False) -> None:
    if not stat.S_ISDIR(st.st_mode):
        raise Refused(f"{shown} is a link or not a directory; move it away first")
    if st.st_uid != uid:
        raise Refused(f"{shown} does not belong to {USER}; nothing was changed")
    if closed and st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise Refused(f"{shown} is writable by others; nothing was changed")


def _make_user(host: Host) -> User:
    argv = ["useradd", "--system", "--create-home", "--home-dir", str(HOME)]
    argv += ["--comment", COMMENT, "--shell", "/usr/sbin/nologin", USER]
    if host.run(argv) != 0:
        raise Refused(f"could not create the system user {USER}")
    user = host.user(USER)
    if user is None:
        raise Refused(f"the system user {USER} was not created")
    record = {
        "user": USER,
        "uid": user.uid,
        "home": str(HOME),
        "created_at": stamp(),
    }
    _write(host, RECORD, json.dumps(record) + "\n", force=True)
    _say(f"made   user {USER}")
    return user


def _dirs(host: Host, user: User) -> None:
    """HOME, its state and workspaces: each opened from the one above without following a
    link, made if missing, and set to the user and 0700 through its own descriptor."""
    with _root_dir(host, HOME.parent, create=False) as parent:
        if parent is None:  # checked above; gone since
            raise Refused("a directory install checked has gone; nothing more was changed")
        home = _open_dir(host, HOME.name, parent, HOME, user)
    try:
        for below in (STATE_DIR, WORKSPACES):
            os.close(_open_dir(host, below.name, home, below, user))
    finally:
        os.close(home)


def _open_dir(host: Host, name: str, parent_fd: int, shown: Path, user: User) -> int:
    try:
        os.mkdir(name, 0o700, dir_fd=parent_fd)
        made = True
    except FileExistsError:
        made = False
    try:
        fd = os.open(name, _dir_flags(), dir_fd=parent_fd)
    except OSError:
        raise Refused(f"{shown} is a link or not a directory; move it away first") from None
    try:
        if made:
            host.fchown(fd, user.uid, user.gid)
        else:
            _their_dir(host, os.fstat(fd), shown, user.uid)
        os.fchmod(fd, 0o700)
    except BaseException:
        os.close(fd)
        raise
    return fd


# install


def _preconditions(host: Host) -> None:
    if host.platform() != "linux":
        raise Refused(
            "install sets up a systemd service: Linux only; elsewhere, macOS included, "
            "run `maity-runner serve` yourself"
        )
    if host.euid() != 0:
        raise Refused("install creates a system user and a system service: run it with sudo")
    if not host.systemd_running() or host.which("systemctl") is None:
        raise Refused("systemd is not running on this machine; run `maity-runner serve` yourself")
    for tool in ("tmux", "runuser", "useradd"):
        if host.which(tool) is None:
            raise Refused(f"`{tool}` is not installed; the runner needs it")


def _kept_hub(text: str) -> str | None:
    """The hub base a configuration's `hub.url` names; None when it does not parse or names
    none that is a hub URL."""
    try:
        table = tomllib.loads(text).get("hub")
    except tomllib.TOMLDecodeError:
        return None
    url = table.get("url") if isinstance(table, dict) else None
    try:
        return hub.hub_base(url) if isinstance(url, str) else None
    except hub.HubError:
        return None


def _check_state_dir(host: Host, base: str, force: bool) -> bool:
    """The configuration install leaves in place, its own (written now) or the existing one
    kept, must keep the credential in the fixed state directory: install pairs and checks
    there, and nowhere else. Resolved as `serve` resolves it for the service user: `~` is
    that user's HOME, the default as config.py has it."""
    text = _read_root(host, CONFIG)
    if text is None or text == starter_config(base):
        return False
    if force:
        # install's own replaces it; a credential paired under one that names another hub is
        # that hub's. One that names no hub tells nothing, and --force is the way to repair it.
        kept = _kept_hub(text)
        return kept is not None and kept != base
    try:
        table = tomllib.loads(text).get("hub")
    except tomllib.TOMLDecodeError:
        raise Refused(f"{CONFIG} does not parse; fix it, or --force writes install's own") from None
    # The pairing would fail on another hub's configuration, but only after the account, the
    # record and the unit are written: compared here, before the first change.
    url = table.get("url") if isinstance(table, dict) else None
    if not isinstance(url, str):
        raise Refused(f"{CONFIG} names no hub.url; fix it, or --force writes install's own")
    try:
        kept = hub.hub_base(url)
    except hub.HubError:
        raise Refused(f"{CONFIG}: hub.url is not a hub URL; fix it, or --force") from None
    if kept != base:
        raise Refused(
            f"{CONFIG} is for the hub {kept}, the pairing URL for {base}; fix it, or --force "
            "writes install's own"
        )
    value = table.get("state_dir") if isinstance(table, dict) else None
    value = config.DEFAULT_STATE_DIR if value is None else value
    if not isinstance(value, str):
        raise Refused(f"{CONFIG}: hub.state_dir is not a path; fix it, or --force")
    if value == "~" or value.startswith("~/"):
        resolved = HOME / value[2:]
    elif value.startswith("/"):
        resolved = Path(value)
    else:
        raise Refused(f"{CONFIG}: hub.state_dir {value!r} is not absolute; fix it, or --force")
    if resolved != STATE_DIR:
        raise Refused(
            f"{CONFIG} keeps the credential in {resolved}; install uses only {STATE_DIR} "
            "(--force writes its own configuration; other paths are the manual steps of "
            "`maity-runner unit`)"
        )
    return False


def _paired(host: Host, user: User | None) -> bool:
    """Whether the fixed state directory holds a credential, read as everything here is:
    each directory opened without following a link, the credential a regular file of the
    service user's. A link or another owner there stops install before any change."""
    if user is None:
        return False  # no account, no home (_check_user): nothing paired
    with _root_dir(host, HOME.parent, create=False) as parent:
        home = _entry(parent, HOME.name)
        if parent is None or home is None:
            return False
        fd = os.open(HOME.name, _dir_flags(), dir_fd=parent)
    try:
        if _entry(fd, STATE_DIR.name) is None:
            return False
        try:
            below = os.open(STATE_DIR.name, _dir_flags(), dir_fd=fd)
        except OSError:
            raise Refused(f"{STATE_DIR} is a link or not a directory; move it away first") from None
        try:
            st = _entry(below, state.CREDENTIAL_FILE)
        finally:
            os.close(below)
    finally:
        os.close(fd)
    if st is None:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_uid != user.uid:
        shown = STATE_DIR / state.CREDENTIAL_FILE
        raise Refused(f"{shown} is a link or not a file of {USER}'s; nothing was changed")
    return True


def _incomplete(host: Host) -> list[str]:
    """Why `serve` would refuse this configuration (exit 78), or nothing."""
    try:
        return config.unsupported(_load_config(host))
    except config.ConfigError as exc:
        return list(exc.problems)


def cmd_install(args: argparse.Namespace, host: Host | None = None) -> int:
    host = host or Host()
    _preconditions(host)
    try:
        args.url.encode("utf-8")  # written to the configuration, after the account is made
    except UnicodeEncodeError:
        raise Refused("the pairing URL is not valid UTF-8; nothing was changed") from None
    base = hub.hub_base(args.url)
    hub.pair_token(args.url)  # a pairing URL, checked before anything changes
    # Everything below is checked before the first change.
    unit = unit_text(host)  # refuses an unquotable path
    for path in (CONFIG, UNIT_PATH, RECORD):
        _root_file(host, path)
    # install's own unit from before the split is rewritten, with --force or without, and the
    # configuration is never written on that path (A2981); one someone edited is refused here,
    # before any change, unless --force, which rewrites it and the configuration as before.
    presplit = presplit_unit(_read_root(host, UNIT_PATH), unit, args.force)
    user = _check_user(host)
    # The kept configuration is checked as an unforced install checks it: --force does not
    # write it on that path, so it cannot stand in for one that names another hub.
    other_hub = _check_state_dir(host, base, args.force and not presplit)
    paired = _paired(host, user)
    if paired and other_hub:
        # --force writes this hub's configuration but cannot pair over the credential: serve
        # would then refuse a credential another hub issued.
        raise Refused(
            f"{STATE_DIR} holds a credential paired under {CONFIG} for another hub, not "
            f"{base}; --force does not pair over it: `maity-runner uninstall --purge`, then "
            "install again"
        )
    code = None if paired else _code(args)
    if user is None:
        user = _make_user(host)
    else:
        _say(f"ok     user {USER}")
    _dirs(host, user)
    if presplit:
        # The upgrade of an install from before the split touches only the unit: the
        # configuration stays exactly as it is, its bytes, mode, owner and inode (A2981), even
        # where it is install's own starter file with a mode someone changed.
        _say(f"kept   {CONFIG} (the upgrade from before the split leaves it as it is)")
    else:
        _write(host, CONFIG, starter_config(base), args.force)
    if host.run(_as_runner(host, ["--version"])) != 0:
        raise Refused(
            f"{USER} cannot run {host.runner()[0]}: install maity-runner where every user can "
            "run it (`sudo pipx install --global maity-runner`, then `sudo pipx install --global "
            "maity` for its agents), then run install again"
        )
    if host.run(["runuser", "-u", USER, "--", "test", "-r", str(CONFIG)]) != 0:
        raise Refused(f"{USER} cannot read {CONFIG}; let it traverse that directory")
    _write(host, UNIT_PATH, unit, args.force or presplit)
    if presplit:
        _say(
            f"updated {UNIT_PATH}: it started `maity runner serve`, which moved to the "
            f"maity-runner package; it starts {host.runner()[0]} now. {CONFIG} is unchanged. "
            f"`systemctl restart {SERVICE}` runs it (agents keep running)"
        )
    if paired:
        _say(f"ok     already paired ({STATE_DIR} holds a credential)")
    else:
        pair = ["pair", args.url, "--code-file", "-", "--config", str(CONFIG)]
        if host.run(_as_runner(host, pair), stdin=code) != 0:
            raise Refused("pairing failed (above); nothing else was started")
    if host.run(["systemctl", "daemon-reload"]) != 0:
        raise Refused("`systemctl daemon-reload` failed")
    problems = _incomplete(host)
    if problems:
        # A service started on this configuration exits 78 and is not restarted: enable it,
        # start it once the configuration is complete.
        if host.run(["systemctl", "enable", SERVICE]) != 0:
            raise Refused(f"`systemctl enable {SERVICE}` failed")
        _say(f"enabled {SERVICE}, not started: {CONFIG} is not complete yet:")
        for problem in problems:
            _say(f"  {problem}")
        for line in next_steps():
            _say(line)
        return 0
    if host.run(["systemctl", "enable", "--now", SERVICE]) != 0:
        raise Refused(f"`systemctl enable --now {SERVICE}` failed")
    _say(f"started {SERVICE}")
    for line in LOGIN_STEPS:
        _say(line)
    # A first check now, before any login (review A2160 of #2125): said as such, since a tool
    # not installed yet or not logged in shows up in it; its exit stays install's.
    _say("a first check, before the logins (run it again after them):")
    return host.run(_as_runner(host, ["check", "--config", str(CONFIG)]))


# What install cannot do, said in the order it has to be done (tsk-2k0jcaxfd0ja: a fresh host
# was left with a configuration that never started and tools nobody had logged in).
# The check comes after the logins: with install = true the tool is installed after the
# start, and check's probe runs Claude Code headless, which needs its login (review A2144 of
# the dialog's PR). Commands as the service's user start where it may enter: sudo keeps the
# caller's directory, which an Ubuntu home (0750) keeps it out of.
CHECK_AS_RUNNER = f"cd / && sudo -u {USER} -H maity-runner check --config {CONFIG}"
LOGIN_STEPS = (
    f"next: log each tool in as {USER} (with install = true the runner installs it first, "
    f"under {HOME}/.local/share/maity-runner/tools/<tool>/versions/<version>/; "
    f"Claude Code: sudo -u {USER} -H sh -c 'cd && exec <that>/bin/claude', then /login; "
    f"Codex: sudo -u {USER} -H sh -c 'cd && exec <that>/codex/bin/codex login'), "
    f"and the forge for git push and maity gh "
    f"(cd / && sudo -u {USER} -H gh auth login, then gh auth setup-git the same way)",
    f"then: {CHECK_AS_RUNNER}",
    'the steps in full: docs/runners.md, "As a service on Linux"',
)


def next_steps() -> list[str]:
    return [
        "next, in this order:",
        f"  1. add [limits] (projects, repositories) and a [harness.<id>] for each tool installed "
        f"on this machine, or that the runner installs (install = true: claude-code and codex "
        f"only), to {CONFIG}; keep its state_dir and workspaces",
        f"  2. sudo systemctl restart {SERVICE}",
        f"  3. {LOGIN_STEPS[0].removeprefix('next: ')}",
        f"  4. {CHECK_AS_RUNNER}",
        LOGIN_STEPS[2],
    ]


# uninstall


def cmd_uninstall(args: argparse.Namespace, host: Host | None = None) -> int:
    host = host or Host()
    if host.platform() != "linux":
        raise Refused("uninstall removes a systemd service: Linux only")
    if host.euid() != 0:
        raise Refused("uninstall removes a system service: run it with sudo")
    # Checked before anything changes: only what install manages, as install would have it.
    user = host.user(USER)
    ours = user is not None and _ours(host, user)
    if args.purge and user is not None and not ours:
        raise Refused(f"the user {USER} was not made by install; --purge changes nothing")
    has_unit = _root_file(host, UNIT_PATH)
    has_config = _usable_config(host, args.force)
    # A user install made whose userdel succeeded on an earlier --purge that stopped later:
    # root's record still names it, so this --purge may finish removing what install made.
    left_uid = _record_uid(host) if user is None else None
    leftover = left_uid is not None
    if ours:
        _check_user(host)
    elif args.purge and left_uid is not None:
        # The account is gone, its directories keep its uid: checked against the record's.
        with _root_dir(host, HOME.parent, create=False) as parent:
            _check_dirs(host, parent, _entry(parent, HOME.name), left_uid, closed=True)
    elif args.purge:
        # Neither an account nor root's record shows install made these trees: they are
        # someone else's, and --purge removes only what install made.
        for tree in (HOME, CONFIG.parent):
            with _root_dir(host, tree.parent, create=False) as parent:
                if _entry(parent, tree.name) is not None:
                    raise Refused(
                        f"{tree} exists, but install made no user {USER}; nothing changed"
                    )
    # The unit's KillMode=process leaves the agents running when the service stops; nothing
    # would supervise them once it is gone (cli/context/runner.md). Not knowing whether any
    # run stops the removal as a failed stop-all does, and is known before the first change.
    stop_agents = (has_unit or ours) and _can_stop_agents(args, host, ours, has_config)
    if has_unit:
        if host.run(["systemctl", "disable", "--now", SERVICE]) != 0:
            _halt(args, f"`systemctl disable --now {SERVICE}` failed")
        else:
            _say(f"stopped {SERVICE}")
    if stop_agents:
        if host.run(_as_runner(host, ["stop-all", "--config", str(CONFIG)])) != 0:
            _halt(args, "`maity-runner stop-all` could not stop every agent (above)")
        else:
            _say("stopped the agents")
    failed = False
    if has_unit:
        _remove(host, UNIT_PATH, tree=False)
        if host.run(["systemctl", "daemon-reload"]) != 0:
            _say("`systemctl daemon-reload` failed; run it once more")
            failed = True
    if not args.purge:
        _say(
            f"kept   {HOME} (state, credential, workspaces), {CONFIG} and user {USER}; "
            "--purge removes them"
        )
        return 1 if failed else 0
    # The account first: a userdel that fails (a process of the user's still running) leaves
    # the account, its trees, the configuration and the record; the service is already
    # stopped and its unit removed. The next --purge goes on from there.
    if ours:
        if host.run(["userdel", USER]) != 0:
            raise Refused(f"could not remove the user {USER}; nothing more was removed")
        _say(f"removed user {USER}")
    if ours or leftover:
        _remove(host, HOME, tree=True)
        _remove(host, CONFIG.parent, tree=True)
        _remove(host, RECORD, tree=False)
    _say("the hub still lists this runner: remove it under Runners in the dashboard")
    return 1 if failed else 0


def _record_uid(host: Host) -> int | None:
    """The uid root's record names for install's account, read as `_ours` reads it; None
    without a record of this account and home."""
    text = _read_root(host, RECORD)
    try:
        record = json.loads(text) if text is not None else None
    except ValueError:
        return None
    if not (
        isinstance(record, dict) and record.get("user") == USER and record.get("home") == str(HOME)
    ):
        return None
    uid = record.get("uid")
    return uid if isinstance(uid, int) and not isinstance(uid, bool) else None


def _can_stop_agents(args: argparse.Namespace, host: Host, ours: bool, has_config: bool) -> bool:
    """Whether `stop-all` can run, checked before any change: when it cannot, uninstall stops
    here, or with `--force` goes on without it."""
    if not ours:
        _halt(args, f"no user {USER} of install's, so `stop-all` cannot run as it")
    elif not has_config:
        _halt(args, f"{CONFIG} is missing or not usable, so `stop-all` cannot find the agents")
    elif not _loads(host):
        _halt(
            args,
            f"{CONFIG} does not load, so `stop-all` cannot find the agents (if the service "
            "never ran, there are none)",
        )
    else:
        return True
    return False


def _usable_config(host: Host, force: bool) -> bool:
    """Whether the configuration is there to read: a regular file of root's that group and
    others cannot write. Anything else at its path stops uninstall before any change, or with
    `--force` is never read."""
    with _root_dir(host, CONFIG.parent, create=False) as fd:
        st = _entry(fd, CONFIG.name)
    if st is None:
        return False
    if (
        stat.S_ISREG(st.st_mode)
        and st.st_uid == host.root_uid()
        and not st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    ):
        return True
    what = f"{CONFIG} is a link, not a regular file of root's, or writable by others"
    if not force:
        raise Refused(f"{what}; nothing was changed (--force goes on without reading it)")
    _say(f"{what}; going on without reading it (--force)")
    return False


def _loads(host: Host) -> bool:
    try:
        _load_config(host)
    except config.ConfigError:
        return False
    return True


def _load_config(host: Host) -> config.Config:
    """The configuration as `serve` would read it, from the text `_read_root` read and
    checked on the descriptor, never by name a second time."""
    path = host.path(CONFIG)
    text = _read_root(host, CONFIG)
    if text is None:
        raise config.ConfigError([f"{path}: no such file; write it first (runner design §5.1)"])
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise config.ConfigError([f"{path}: not valid TOML ({exc})"]) from None
    return config.parse(raw, path)


def _halt(args: argparse.Namespace, what: str) -> None:
    """The agents may still run: removing the unit or the state now would leave them on files
    that are gone. `--force` goes on anyway."""
    if not args.force:
        raise Refused(f"{what}; nothing was removed (--force removes it anyway)")
    _say(f"{what}; going on (--force)")


def _code(args: argparse.Namespace) -> str:
    return pairing_code(
        args, "the pairing code is empty (--code or --code-file; none is needed once paired)"
    )


def pairing_code(args: argparse.Namespace, empty: str) -> str:
    """The code from `--code`, or from `--code-file` (stdin with `-`), stripped. Refused for a
    file that cannot be read as UTF-8, and with `empty` for an empty code. `install` and `pair`
    both read it here."""
    try:
        if args.code_file == "-":
            text = sys.stdin.read()
        elif args.code_file is not None:
            text = Path(args.code_file).read_text(encoding="utf-8")
        else:
            text = args.code or ""
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused(f"--code-file {args.code_file}: cannot be read ({exc})") from None
    code = text.strip()
    if not code:
        raise Refused(empty)
    return code
