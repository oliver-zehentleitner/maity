"""What an agent's sandbox may not read: the secrets in the agents' home, the runner's own state
and configuration, the other clones' credentials and the other placements' scratches."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from . import workspace
from .asuser import REALPATHS, AsUser, present

# In the agents' home: logins and keys a sandboxed command never needs. A list, so not every
# secret a home can hold; the README says so. The forge login (gh) is not among them: it is
# hidden where push goes through the runner and the GitHub repository answers without a login,
# and in a sandboxed Claude Code placement of a GitLab repository (FORGE_LOGIN). glab's is: no
# push in the sandbox needs it, and on GitLab the API is on the host git reaches, so a glab
# login is an API credential to repository code (cli/context/runner.md).
HOME_SECRETS = (
    ".ssh", ".gnupg", ".codex", ".claude", ".claude.json", ".git-credentials", ".netrc",
    ".config/maity-runner", ".local/state/maity-runner", ".aws", ".azure", ".config/gcloud",
    ".kube", ".docker", ".local/share/opencode", ".config/opencode", ".gemini",
    ".config/glab-cli",
)  # fmt: skip
# In the agents' home too: where `maity` keeps the state of agents joined by hand outside a
# clone (maity's state.py), which `maity` alone reads. Hidden from a sandbox outside which
# `maity` runs (MAITY_OUTSIDE_HARNESSES: Claude Code's). Not from the others: Codex's `maity`
# runs inside its sandbox and reads the home's own `env-secret` there for `maity resume`
# (maity's environment.py), and agy keeps the test slots' default under it (tools/run_slot.sh).
MAITY_HOME_STATE = (".local/state/maity",)
MAITY_OUTSIDE_HARNESSES = ("claude-code",)
# In the agents' home too: gh's login directory, which `maity gh` and `maity git push` use
# outside the sandbox. Hidden from a sandboxed Claude Code placement whose push goes through
# the runner and whose GitHub repository answers without a login (`Supervisor._forge_login`);
# a private repository's placement is unchanged until `maity git fetch` or a per-repository
# token. Hidden too from a sandboxed Claude Code placement of a GitLab repository, public or
# not and without asking: gh's login is GitHub's and serves no git call there.
# A directory only: a gh login kept in the macOS Keychain is not covered.
FORGE_LOGIN = (".config/gh",)


def private_paths(
    state_dir: Path | None, home: Path, clone: Path, others: Sequence[Path] = (),
    extra: Sequence[Path] = (), here: bool = True, maity_outside: bool = False,
    forge_login: bool = False,
) -> tuple[Path, ...]:  # fmt: skip
    """What no sandboxed command may read: the runner's state (on the runner's machine), the
    secrets in the agents' home, other clones' credentials (`others`) and `extra` (the
    runner's configuration, the agents' own files). A path that contains the clone is left
    out: it would hide the clone itself. Paths on an ssh host (`here` false) are never
    resolved against this machine's file system. With `maity_outside` (a harness whose `maity`
    runs outside its sandbox), MAITY_HOME_STATE in the agents' home as well; with
    `forge_login`, FORGE_LOGIN there too."""

    def norm(path: Path) -> Path:
        return path.resolve() if here else path

    clone = norm(clone)
    # The home resolved too: with a link in its path, its secrets and the runner's own
    # configuration (resolved) would no longer be seen as one inside the other
    # (adapters.outermost).
    found = [*((norm(state_dir),) if state_dir else ()),
             *(norm(home) / n for n in HOME_SECRETS),
             *(norm(home) / n for n in (MAITY_HOME_STATE if maity_outside else ())),
             *(norm(home) / n for n in (FORGE_LOGIN if forge_login else ()))]  # fmt: skip
    found += [*others, *(norm(path) for path in extra)]
    return tuple(dict.fromkeys(p for p in found if p != clone and p not in clone.parents))


# The fail-closed listings below decide with stat, never with pathlib's predicates, which stop
# raising from Python 3.14 (asuser.present, tsk-0tje3vzzedtx).
def _is_dir(path: Path) -> bool:
    return present(path, "-d")


def _is_link(path: Path) -> bool:
    return present(path, "-L")


def _is_present(path: Path) -> bool:
    return present(path, "-e")


def other_credentials(workspaces: Path, clone: Path, as_user: AsUser) -> list[Path]:
    """The credential directories of the other clones under `workspaces` as they stand now,
    a workspace folder's clone `repo` included
    (a clone made later is covered from the agent's next start), listed as the agents' user,
    who owns them and may be the only one able to list them. A start whose other clones
    cannot be checked completely is refused (`workspace.Refused`): an unreadable directory
    could hide a credential, and the sandbox would start without its deny. Each is named
    where it lies, as the agents' side resolves it; one inside the workspaces root is named
    below `workspaces` as given (resolved here), the form the clone's own path and the
    root's deny have."""
    root = workspace.agents_root(workspaces, not as_user.here)
    refused = workspace.Refused("harness_refused")
    if as_user.direct:
        found: list[Path] = []
        try:
            for project in root.iterdir() if _is_dir(root) else ():
                if _is_dir(project) and not _is_link(project):
                    found += [c / ".git" / "maity" for d in project.iterdir()
                              for c in (d, d / workspace.REPO)
                              if _is_dir(c / ".git" / "maity")]  # fmt: skip
        except OSError as exc:
            raise refused from exc
        real_root, real_clone = root, clone.resolve()
    elif not as_user.exists(root, "-d"):
        return []  # no clone yet: nothing to hide
    else:
        real_root, real_clone = _canonical([root, clone], as_user, refused)
        found = _listed(real_root, as_user, refused)
    own = _below_root(real_clone, real_root, root) / ".git" / "maity"
    named = {_below_root(p, real_root, root) for p in _canonical(found, as_user, refused)}
    return sorted(named - {own})


def other_scratches(
    workspaces: Path, own: Path | None, as_user: AsUser, host: str = ""
) -> list[Path]:
    """The other placements' scratches under `workspaces`, so the sandbox hides them as it hides
    the other clones' credentials (tsk-w7qtcbzcshn9, the security review of #2032), in both
    layouts while the former one lasts (tsk-c7zzd440x8pn):
    - in the holder `<root>/.scratch/<project>/<placement id>` (workspace.scratch_of), another
      project's directory is named whole, and in the own project's each other entry; Claude
      Code's settings also deny the whole holder and open the own scratch again
      (adapters.claude_settings), which covers a scratch of any project made after the start;
    - in the former `<root>/<project>/.scratch/<placement id>`, another project's `.scratch` is
      named whole (tsk-07dwr3t80rg0), and in the own project's each other entry; a start in the
      holder names every one of them whole, so each stays private until none is left.
    Named as scratch_of names them: below the root resolved here, as given on an ssh host. A
    listing that cannot be completed refuses the start (`workspace.Refused`): an unreadable
    directory could hide one, and the sandbox would start without its deny; so does a holder
    that is a link or no directory."""
    root = workspace.agents_root(workspaces, host)
    refused = workspace.Refused("harness_refused")
    own_holder = own.parent if own is not None and own.parent.name == workspace.SCRATCH else None
    own_project = (own.parent if own is not None and own_holder is None
                   and own.parent.parent.name == workspace.SCRATCH else None)  # fmt: skip
    new_holder = root / workspace.SCRATCH
    found: list[Path] = []
    if as_user.direct:
        try:
            if _is_link(new_holder) or (_is_present(new_holder) and not _is_dir(new_holder)):
                raise refused
            if _is_dir(new_holder):
                if not os.access(new_holder, os.R_OK | os.X_OK):
                    raise refused
                for project in new_holder.iterdir():
                    named = new_holder / project.name
                    if named != own_project or _is_link(project):
                        if _is_dir(project) and not _is_link(project) and not os.access(
                                project, os.R_OK | os.X_OK):  # fmt: skip
                            raise refused
                        found.append(named)
                        continue
                    found += [named / e.name for e in project.iterdir()]
            for project in root.iterdir() if _is_dir(root) else ():
                holder = project / workspace.SCRATCH
                if _is_link(project) or _is_link(holder) or not _is_dir(holder):
                    continue
                named = root / project.name / workspace.SCRATCH
                if named != own_holder:
                    # Named whole, but only once it can be read and searched, as the delegated
                    # listing checks (`-r`, `-x`): an unreadable `.scratch` still refuses the start.
                    # Its kind came from stat above (_is_dir); os.access is no pathlib predicate
                    # and answers False on any error, so it fails closed on 3.14 too.
                    if not os.access(holder, os.R_OK | os.X_OK):
                        raise refused
                    found.append(named)
                    continue
                found += [named / e.name for e in holder.iterdir()]
        except OSError as exc:
            raise refused from exc
    elif as_user.exists(root, "-d"):
        # The root with a trailing slash, so a root that is a link is listed through it; only the
        # projects' own `.scratch` (never a clone's content, which may be unreadable) is read.
        # The separator added only when absent: a root of `/` given as `//` comes back from find
        # as `//<project>/...`, which is not below `/` for Path and would be lost (A1930).
        given = str(root) if str(root).endswith("/") else f"{root}/"
        listed = as_user.run(["sh", "-c", _SCRATCHES, "sh", given])
        if listed.returncode != 0:  # some `.scratch` could not be read: the list may be short
            raise refused
        for entry in listed.stdout.split("\0"):
            # Told apart by depth below the root and the literal holder name at a fixed place,
            # never by a name the agents' user could pick: `.scratch/<project>` is a project's
            # directory in the holder and `.scratch/<project>/<name>` an entry in it;
            # `<project>/.scratch` is a former holder and `<project>/.scratch/<name>` an entry
            # in one. A project's name never starts with a dot (workspace.TOKEN), so the two
            # cannot be confused. Anything else (not below the root, another depth) means the
            # script and this parser are out of step: refuse, never skip, since a skipped
            # record shortens the denies.
            if not entry:  # after the last NUL
                continue
            try:
                parts = Path(entry).relative_to(root).parts
            except ValueError as exc:
                raise refused from exc
            if len(parts) not in (2, 3):
                raise refused
            if parts[0] == workspace.SCRATCH:
                named = new_holder / parts[1]
                if len(parts) == 2 and named != own_project:
                    found.append(named)
                elif len(parts) == 3 and named == own_project:
                    found.append(named / parts[2])
                continue
            if parts[1] != workspace.SCRATCH:
                raise refused
            named = root / parts[0] / workspace.SCRATCH
            if len(parts) == 2 and named != own_holder:
                found.append(named)
            elif len(parts) == 3 and named == own_holder:
                found.append(named / parts[2])
    return sorted(set(found) - ({own} if own is not None else set()))


# Under the root given (with a trailing slash), one NUL after each record:
# - in the holder `.scratch`, every project's directory and every entry in it (a holder that is
#   a link or no directory ends with 3, as on the direct side);
# - every project's former `.scratch` and every entry in it: the projects are the root's own
#   entries (a project's name never starts with a dot, workspace.TOKEN, so the glob never takes
#   the holder), a project or a `.scratch` that is a link is skipped, as on the direct side.
# A root, a project or a directory that cannot be read and searched ends with 3, as a
# PermissionError does on the direct side: it could hide a scratch (the review of #2032).
_SCRATCHES = r"""[ -r "$1" ] && [ -x "$1" ] || exit 3
n=$1.scratch
if [ -e "$n" ] || [ -L "$n" ]; then
  [ -d "$n" ] && ! [ -L "$n" ] || exit 3
  [ -r "$n" ] && [ -x "$n" ] || exit 3
  for p in "$n"/*; do
    [ -e "$p" ] || [ -L "$p" ] || continue
    if [ -d "$p" ] && ! [ -L "$p" ]; then
      [ -r "$p" ] && [ -x "$p" ] || exit 3
      find "$p" -maxdepth 1 -print0 || exit 3
    else
      printf '%s\0' "$p"
    fi
  done
fi
for p in "$1"*; do
  [ -d "$p" ] && ! [ -L "$p" ] || continue
  [ -r "$p" ] && [ -x "$p" ] || exit 3
  h=$p/.scratch
  [ -d "$h" ] && ! [ -L "$h" ] || continue
  [ -r "$h" ] && [ -x "$h" ] || exit 3
  find "$h" -maxdepth 1 -print0 || exit 3
done
[ -r "$1" ] && [ -x "$1" ] || exit 3"""


# For each clone entry given: its two places for a credential, looked at through a link as
# Path.is_dir does on the direct side, one NUL after each found. A place that cannot be
# looked at (a directory on its way, where it lies, that cannot be searched) ends the
# listing with 3, as a PermissionError does there: it could hide one. Only `test` and
# `readlink -n` (no `realpath -m`, which not every system has; `-n` keeps a name's own
# last line break on every system). Links the system does not resolve are followed here
# one by one; what cannot be checked completely (a loop, a chain too long to follow, a
# place that cannot be searched) ends the listing with 3: the start is refused.
_SLOTS = r"""blocked() (
  q=$1 n=${3:-0}
  if [ -e "$q" ]; then
    if [ "$2" = self ] && [ -d "$q" ] && ! [ -x "$q" ]; then exit 0; fi
    exit 1
  fi
  p=${q%/*}
  [ -n "$p" ] || p=/
  if [ "$p" != "$q" ] && blocked "$p" self "$n"; then exit 0; fi
  [ -L "$q" ] || exit 1
  [ "$n" -lt 40 ] || exit 0
  t=$(readlink -n -- "$q" && printf x) || exit 0
  t=${t%x}
  case $t in /*) ;; *) t=${p%/}/$t ;; esac
  blocked "$t" "$2" $((n + 1))
)
for d; do
  for c in "$d" "$d/repo"; do
    for q in "$c" "$c/.git"; do
      if blocked "$q" self; then exit 3; fi
    done
    if blocked "$c/.git/maity" parent; then exit 3; fi
    if [ -d "$c/.git/maity" ]; then printf '%s\0' "$c/.git/maity"; fi
  done
done"""


def _listed(root: Path, as_user: AsUser, refused: workspace.Refused) -> list[Path]:
    """The credential directories under the real directory `root`, listed as the agents'
    user on their side, as the direct side lists them: every clone's two places for one
    (`<clone>/.git/maity`, `<clone>/repo/.git/maity`) under every project that is not a
    link, looked at through a link."""
    entries = as_user.run(["find", str(root), "-mindepth", "2", "-maxdepth", "2", "-print0"])
    if entries.returncode != 0:  # some directory could not be read: the list may be short
        raise refused
    clones = [d for d in entries.stdout.split("\0") if d]
    if not clones:
        return []
    checked = as_user.run(["sh", "-c", _SLOTS, "sh", *clones])
    if checked.returncode != 0:
        raise refused
    return [Path(p) for p in checked.stdout.split("\0") if p]


def _below_root(path: Path, real_root: Path, root: Path) -> Path:
    """`path`, resolved on the agents' side, named below `root` when it lies in `real_root`
    (what `root` resolves to there); a path outside it stays as it was resolved."""
    try:
        return root / path.relative_to(real_root)
    except ValueError:
        return path


def _canonical(paths: list[Path], as_user: AsUser, refused: workspace.Refused) -> list[Path]:
    """`paths` as the agents' side resolves them, so that a path's place in the listing is
    its place on disk (adapters.outermost compares them as written). Resolved where the
    agents run, as their user; any path that cannot be resolved fails closed."""
    if not paths:
        return []
    if as_user.direct:
        try:
            return [path.resolve(strict=True) for path in paths]
        except OSError as exc:
            raise refused from exc
    done = as_user.run(["sh", "-c", REALPATHS, "sh", *(str(path) for path in paths)])
    resolved = [Path(p) for p in done.stdout.split("\0")[:-1]]
    if done.returncode != 0 or len(resolved) != len(paths):
        raise refused
    return resolved
