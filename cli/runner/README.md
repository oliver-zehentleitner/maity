# maity-runner — the Maity runner

`maity-runner` starts and stops coding agents on this machine, or on
hosts it reaches over SSH, for a Maity hub: on the placements a person
approved ([`docs/api.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/api.md) §15). It is the runner half of
the [`maity`](https://pypi.org/project/maity/) CLI, in a package of its
own, and depends on `maity` at exactly its own version: the agents it
starts use `maity`, and so does the runner for what it does as the
agents' user. Standard library only, Python 3.11 or newer, Linux or
macOS.

```sh
pipx install maity-runner && pipx install maity   # both, at one version; upgrade them together
maity-runner --version
```

For the systemd service, `sudo pipx install --global maity-runner && sudo pipx install
--global maity` (below). One call per package: an older pipx fails on several packages in
one call (before 1.4), or skips one when another is already installed (1.4 to 1.6). [`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md) is the guide: setting a
runner up, the configuration, the harnesses, and what an agent can
reach.

Before 0.1.0 these commands were `maity runner <command>` in the
`maity` package; they take the same arguments. That form now only names
`pipx install maity-runner` and exits 4 (78 for `serve`, so a systemd
unit from before the split stops instead of restarting); `sudo
maity-runner install <pairing url>` updates such a unit of its own (see
"Upgrading from `maity runner`" below). What the runner starts as the
agents' user (the supervised loop, the hook, the pane's log, the file
operations on the agents' side) stays in `maity` as the internal
`maity runner loop`, `plaincall` and the like: an ssh host needs only
`maity`.

## `maity-runner`

The runner never reads `MAITY_STATE_DIR`: its state lives under
`hub.state_dir` of its own configuration.

```sh
maity-runner pair https://<hub>/r/<token> --code K3PF-9QZD-1MWA   # or --code-file - (stdin)
maity-runner check                                               # exits 1 on any error
maity-runner check --explain                                     # what is required, and defaults
```

`pair` exchanges the single-use code for the runner's credential and
writes it to `<state_dir>/credential` (0600, directory 0700, never
printed). Without a configuration it writes
`~/.config/maity-runner/runner.toml` with the hub and the default
`state_dir`; you add `[limits]` and a `[harness.<id>]`. A configuration
for another hub, or a state directory that already holds a credential,
that others can reach, or that this user cannot create, is refused with
exit 2 before the single-use code is sent. After the exchange the
credential is written first; if the configuration then cannot be
written, `pair` says so and prints what to put in it. `--config` (or
`MAITY_RUNNER_CONFIG`) names another file.

`check` validates the configuration, refusing unknown keys by name, then
the state directory and credential modes, tmux and the workspaces, each
harness binary and its version, the OS sandbox prerequisites for Claude
Code, allow rules and hooks in the agents' user's own Claude Code settings
that every agent would inherit, a Claude Code version other than the one
its sandbox was checked with (a warning; a newer one only a note under
`track = "newest"`), a configuration file others could
change (a warning), and finally `GET /health` on the hub
(`--offline` skips it). On the local backend it also warns about what the
host lacks for the configuration: an `agent_path` entry that does not
exist (naming the agents' real home when the entry lies under a home that
is not there, such as `/home/maity-runner` for the service's user, whose
home is `/var/lib/maity-runner`), a program a repository's `allow` rule
names that is not on `agent_path` (`make` for `make *`), gh missing from
the runner's `PATH` for a grant with `pull_requests = true` (`maity gh`
finds it at its next call once installed), and gh without a login stored
for the agents' user (`~/.config/gh/hosts.yml`). A minimal configuration:

```toml
[hub]
url = "https://maity.example.org"

[limits]
projects = ["oliver/maity"]   # full names <owner>/<slug>; an earlier name of a project matches too
repositories = ["github.com/oliver-zehentleitner/maity"]   # or "github.com/oliver-zehentleitner/*"

[harness.claude-code]
modes = ["interactive", "supervised"]
```

`require_sandbox` under a `[harness.<id>]` decides when a start without
the harness's OS sandbox is refused. `true`: always. Unset (the
default): only when Claude Code's sandbox tools are there but its
version keeps the sandbox off (older than 2.1.295, a prerelease of it,
or unknown). `false`: never; the agents then run unsandboxed where the
sandbox is off. A sandboxed Claude Code start is also refused while
managed Claude Code settings set `disableAllHooks` or
`allowManagedHooksOnly`, or the agents' user's settings set
`allowManagedHooksOnly`
([`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#git-in-an-agents-session)).

`install = true` and `update = "daily"` under `[harness.claude-code]`,
`[harness.codex]`, `[harness.opencode]` or `[harness.antigravity]` let
the runner install that tool and keep it current in
`~/.local/share/maity-runner/tools/` (default off; local backend,
`single` layout only; no `binary` with them). It runs no vendor install
script: it fetches the exact release and checks Claude Code's signed
manifest with `gpgv` (needed on the machine), Codex's SHA-256 from
GitHub, OpenCode 2's SHA-512 from the npm registry, or agy's SHA-512
from its vendor manifest (no signature exists; agy updates itself), and
refuses otherwise. `maity-runner tools` lists the versions,
`maity-runner tools rollback <tool>` swaps the kept one in for new
sessions ([`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#keeping-the-harness-tools-current)).
`track` under `[harness.claude-code]` chooses what its update takes:
`"checked"` (the default) at most the version whose sandbox was checked,
never going back on its own from a newer one, `"newest"` every new
release, which `check` notes as unchecked
([`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#which-claude-code-version-the-update-takes)).
`[maity] update` is not carried out yet; `check` and `serve` refuse it.

Repository entries and the project's repository URL are compared after
the same normalisation: scheme and user dropped, one trailing `/` and one
`.git` at the end of the name dropped, host lowercased, a port kept
(`host:2222/owner/name` is another repository than `host/owner/name`). An
entry may also be written as an https or ssh URL or in git's scp form,
`git@host:owner/name`. In an entry, digits after the colon followed by
`owner/name` are a port (`git@host:2222/owner/name`); in a clone's remote
git reads them as part of the path, so the runner does too. A clone's
remote is read as git holds it: with whitespace around it, or as a
transport helper (`helper::address`), it matches no repository. Spaces
around an entry are dropped. The path has as many segments as the hub
stores: exactly `owner/name` on github.com and bitbucket.org, 2 to 22
on every other host (a GitLab group, its subgroups and the project,
`gitlab.com/group/sub/name`). Each segment is as the hub takes it:
letters, digits, `.`, `_` and `-`, never `.`, `..` or a bare `-`, not
ending in `.git` or `.atom`. A local path, a value with a space, a
control character, `?`, `#`, `\` or `%`, an empty path segment, a path
with too few or too many segments and a malformed user, host or port
are refused, each with what is wrong with it. The only wildcard is `*`
as the whole last segment: `host/owner/*`, or `host/group/sub/*` for
the projects directly in `group/sub`, not those in its subgroups. Write
a GitLab entry as an `https://` URL or bare `host/path`: in the scp
form, a first segment of digits followed by two more is read as a port
(`git@host:2222/group/name`), and GitLab allows numeric group names.
The clone gate checks the project's URL by the same rule, every
segment included.

A repository can get more than the default grant, in a table of its own:

```toml
[repositories."github.com/oliver-zehentleitner/maity"]
allow = ["make test", "python3 -m pytest *"]   # commands the agent may run
network = ["pypi.org"]                         # hosts the sandbox may reach
```

Claude Code applies an entry as written, so end it with ` *` where the
command takes arguments: `pytest` alone allows only a bare `pytest`.
[`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#letting-agents-run-a-repositorys-checks)
shows the entries for a Python repository's checks.

Each `allow` entry is a plain command: a program (a name or a path),
then arguments of letters, digits and `_ . / = : @ % + , -`, separated
by single spaces, with `*` allowed in an argument. Anything else is
refused when the configuration is read: a variable assignment in front
(`FOO=1 make`, `FOO+=1 make`), `env` under any path, quotes, `$`,
backticks, backslashes and shell operators, a `:` in the program
(Claude Code's `prog:*` form: write `prog *`), `maity` as the program,
and `maity` as any part of an argument (between `/`, `:`, `=` and the
other separators, so `C:/bin/maity.exe` and `--exec=maity` too), in any
case or with a Windows extension. `maity` is the runner's own rule.

`python_tools` names directories of the clone whose scripts a sandboxed
Claude Code session may run as `python3 <dir>/<name>.py` with plain
arguments, from the clone's root:

```toml
[repositories."github.com/oliver-zehentleitner/maity"]
python_tools = ["tools", "web/tools"]
```

Each entry is a path relative to the clone's root of up to four names
of letters, digits, `_` and `-`, joined by `/`: no `.`, so no `..` and
no hidden directory. The default is none. The runner writes the
matching rules only where the sandbox is on and the hook is its own
(not on an ssh host), and its hook holds such a line to that exact form
([`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#letting-agents-run-the-repositorys-own-python-tools)
has the rules and a full configuration). The sandbox stays the boundary.

Every agent commits as the identity in `[git]`, author and committer
alike:

```toml
[git]
name = "Your Team"
email = "team@example.org"
```

Both keys are required in the table. Without it agents commit as
`Maity agent <maity-agent@invalid>`, and `check` warns while a harness
other than `stub` is configured. The runner sets `GIT_AUTHOR_NAME`,
`GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME` and `GIT_COMMITTER_EMAIL` in
every session, which win over the clone's and the agents' user's git
configuration; `git config` is not granted. It is a default, not a
lock: `git commit --author` sets another author, and a program the
session runs, such as an allowed check, can start git with an
environment of its own. Both values take only characters Python's
`str.isprintable()` accepts (no control or format characters). A name
with `<` or `>` or spaces at either end, and an address without exactly
one `@` or with spaces, are refused too, since git would change or
refuse them.

Which forge a repository is on is this file's to say, never the hub's:
`gitlab.com` is GitLab built in, and other GitLab hosts are listed in
`[forges]`, a lower-case host without a port each, with the kind
`gitlab`:

```toml
[forges]
"gitlab.example.org" = "gitlab"
```

Every host not listed is GitHub's. `github.com` cannot be listed and
`gitlab.com` cannot be given another kind. A GitLab repository's
`pull_requests` and `push` records get a first line `gitlab` (GitHub's
records stay as they were); `maity gh` refuses a GitLab repository
(the lead's merge there, `maity glab mr merge`, is not usable yet), and
`maity git push` refuses one that has no push key (below), and `check` warns about a host that is GitLab by its
name but not listed, and about a glab login in the agents' home. Update
`maity` on every target first or together with the runner, then list a
GitLab host: an older `maity` refuses the GitLab records
([`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#gitlab-repositories)).
`serve` logs a warning, on each hello and at each placement start, where
the kind the hub's own list `MAITY_FORGE_HOSTS` gives a host differs from
`[forges]`; this file still decides.

A GitLab repository can be given a push key: an ssh key that may write
that one repository (a deploy key with write access), in a file of the
runner's user, and the host's ssh keys in a `known_hosts` file:

```toml
[repositories."gitlab.example.org/group/sub/name"]
push_key = "/var/lib/maity-runner/push-keys/group-sub-name"

[forge_ssh."gitlab.example.org"]
known_hosts = "/etc/maity-runner/gitlab.known_hosts"   # required
port = 22                                              # the default
```

A Claude Code placement of that repository that starts with its sandbox
on, on the local backend, then pushes with `maity git push`: the runner
starts one `ssh-agent` per placement as the agents' user, hands it the
key on standard input, and writes the `push_ssh` record that names the
agent's socket; `git push` itself is denied in that session. A Codex
placement of that repository that starts with its sandbox on, on the
local backend, gets the key the same way; its `maity git push`, which
runs inside Codex's sandbox and reaches neither the socket nor the forge,
writes a push request into the clone's `.git/maity`, and the runner,
which marks that it serves them there (`push_requests`, `v1`), runs the
push outside the sandbox as the agents' user and writes the answer back.
Each tick serves at most one request per placement, in a thread of its
own per placement, so a push of up to 605 s does not hold up the tick
([the push request](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#the-push-request-of-a-codex-placement)).
[`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#as-a-service-on-linux)
(step 7) has how to make the key and the `known_hosts` file. `maity-runner
check` reads both files as a start would, a failure an error, and says
who gets a push key; `serve` logs `push key: offered (SHA256:…)` or
`push key: none (…)` with the reason at each start of such a placement.
What the checks ask:

- `push_key`: an absolute path; a regular file, the path itself no link,
  the runner user's own, mode 0600 (nothing for group or others), at most
  16 KiB, a private key in ssh's text form (whether it needs a passphrase
  shows only when it is loaded, which then fails). Only for
  a repository on a host `[forges]` lists as GitLab, written without a
  port, whose host has a `[forge_ssh]` table; anything else is a
  configuration error.
- `known_hosts`: an absolute path; a regular file of the runner's user or
  root, not writable by group or others. The runner takes the lines whose
  host field names exactly the host (or `[host]:port` for a port other
  than 22), 1 to 16 of them, without their comments. Every other line
  that speaks about that name is an error, never skipped: a line with a
  marker (`@cert-authority`, `@revoked`), a pattern (`*`, `?`) or a
  negation (`!`) that matches it, the way ssh matches a name (brackets
  stand for themselves, the case of letters does not count). A marker on
  a hashed name is an error too, since the runner cannot read which host
  it is for. A hashed name without a marker is passed over: write the
  host's name.
- The path of the socket the agent will listen on,
  `agents/<placement id>/push/agent.sock` in the agents' files directory:
  it must fit a Unix socket's path (107 bytes on Linux, 103 on macOS) and
  hold only letters, digits, `.`, `_`, `-` and `/`. A state directory
  with a space in its path, or one too deep, gets no push key; the socket
  is not moved elsewhere.
- The tools: `ssh` on the runner's `PATH` (the record names the one the
  runner found), `ssh-agent` and `ssh-add` on the agents' `PATH`.

The key's text is in no file on the agents' side, no record, no log line
and no argument; the log names the key by its public fingerprint, and
the key file is among the paths the sandbox denies. The loading program
gets no terminal and no asking program, so a key with a passphrase fails
to load and nothing waits for one. The record is written last, after the
agent holds the key, and emptied first, before the agent is ended.

Each tick, a placement without a live session has neither record nor
agent: whatever ended the session, and also after a runner restart or
with the `push_key` taken out of the configuration, the record is
emptied and the agent ended in the tick that sees the session gone. A
tick judges a record and its agent only by a reading of the sessions it
took after their start had finished, so a start that is done while a
tick runs keeps both. Records and agents exist on the local backend
only: on an ssh host the runner starts none and asks for none. An
end is a SIGTERM, up to 2 s of looking, then a SIGKILL and 2 s more; the
agent's directory goes only once the agent is seen gone. One that cannot
be seen to end keeps its directory (its record is empty by then), gets
no second agent beside it, is named in the log and is tried again a
minute later.

No session starts beside a record that is not known to be empty. Every
start on the local backend looks at its placement's record path first,
also on a runner whose configuration names no `push_key` (it may have
named one before a restart): one look per start, an `lstat` where the
agents run as the runner's user, one call through sudo where they have a
user of their own. A start that gets no key empties what an earlier
start left; if the look gets no answer or the record cannot be emptied,
the start fails, with the reason in the log, and is tried again as any
start that fails. Host key lines that are each valid can still make the
record longer than the 16384 bytes maity reads; `check` reports that as
an error for the repository. `ssh-agent` and `ssh-add` are looked up on
`agent_path` at each start, as `check` looks them up, and run by the
paths found.

A repository whose URL carries a port gets no push key: write the entry,
and the project's repository URL on the hub, without one, and give the
ssh port in `[forge_ssh]`. Other harnesses (opencode, agy), Claude
Code and Codex without their sandbox, and ssh hosts get no push key yet; `check` and
the log say so for each.

A GitLab repository's lead merges with `maity glab mr merge`, which calls
GitLab's API itself with a token it reads at each call from a file the
grant names:

```toml
[repositories."gitlab.example.org/group/sub/name"]
pull_requests = true
lead = true
forge_token_file = "/etc/maity-runner/tokens/group-sub-name.token"
```

- `forge_token_file`: the path of the token file where the agents run (on
  an ssh host, a path of that host), exactly as it is written into the
  record: absolute, no empty, `.` or `..` segment, no `/` at its end,
  printable characters only, at most 4096 bytes; `~` is not expanded. Only
  for a repository on a host `[forges]` lists as GitLab; anything else is
  a configuration error. A token in an environment variable is not built:
  `forge_token_env` is refused in words.
- The file: one line with the token (printable ASCII without a space, at
  most 2048 characters), a regular file of at most 4096 bytes that the
  agents' user can read, the path itself no link.

At each start of a placement that gets the lead record (`pull_requests`
and `lead`, any harness but Codex, local and ssh targets, with or without
a sandbox), the runner writes the record `forge_token` beside it in
`agents/<placement id>/git`: `v1`, then `file <path>`. The record names
the file and never holds the token, and the runner does not open the file
at a start. Without the key, or without the lead record, the record is
written empty, which clears one an earlier start left. The start prompt
of such a placement names `maity glab mr merge` for the project's lead,
and `serve` logs `forge token: file, kept out of the session's sandbox`,
`forge token: file, readable by every command of the session` or
`forge token: none (…)` with the reason; no log line holds the path or
the token.

`maity` reads a token file as the agents' user, so every process of that
user outside a sandbox can read it too: the harness itself, an
unsandboxed session, any session on a harness without a sandbox. The
runner keeps the file out of a sandbox's reach and does no more: every
grant's token file is among the paths each sandbox is denied, as the push
key files are. Under Claude Code's sandbox that keeps the file from the
session's commands, since `maity` runs outside it; on opencode, and in
Claude Code without its sandbox, every command of the session can read
the file. On agy the runner names the file among the paths that harness
is denied, but whether that keeps a session's command from the file is
not established, so the file counts as readable by every command there
too. Choose the token's kind, scope and role with that in mind;
a project access token of the one project reaches least. The runner warns
and does not refuse, and neither it nor the hub limits which kind of
token it is or how many repositories one file serves.

`maity-runner check` reads each token file as the merge command reads it,
as the agents' user (in-process where the agents run as the runner's
user, through sudo where they have a user of their own), and says what it
finds. Every finding is a warning, never an error: the file is missing,
not readable by the agents' user, a link, no regular file, larger than
4096 bytes, or not exactly one line with a token; group or others can
read or write it; the grant lacks `pull_requests` or `lead`; the repository entry has a port,
which the merge command refuses. Once per runner it says who can read a
token file: every process of the agents' user outside a sandbox, the
`single` layout, each harness. A file on an ssh host is not looked at.
No line of `check` holds the token or any part of it.

The warning about group or others is one line per file. It says who can
do what (`group can read`, `others can read and write`) with the mode in
octal; an execute bit alone is no finding. Its remedy depends on who owns
the file. `check` knows the owner, not who is in the file's group, so for
another user's file the line names the prerequisite before the command:

- The agents' user owns the file: `chmod 600 <path>` keeps it to that
  user.
- Another user owns it (root, say): first make the file's group one whose
  only member is the agents' user, then `chmod 640 <path>` gives the read
  to that group alone. Without that group the command
  takes the read of the agents' user away, and the line says so.
  When the group's read is all the mode gives, the line names no command:
  every member of that group reads the token, so keep the group to the
  agents' user alone.
- `check` could not tell who owns it: both ways, each with its condition.

The path in a printed command is quoted for a shell.

For agents that open their pull requests themselves, set `pull_requests`:

```toml
[repositories."github.com/oliver-zehentleitner/maity"]
pull_requests = true
```

The agents then run `maity gh pr create --title <title> --body-file <file>`
(or `--body <text>`, with `--base`, `--head`, `--draft`; the body at
most 65536 bytes, the forge's limit; the other files maity reads for a
placed agent may have 10 MiB, except the image of `maity profile avatar`,
1 MiB) and
`maity gh pr view [<number> | <branch>] [--json <fields>] [--comments]`.
Without `--json`, `pr view` prints the number, title, state, branches,
author, link and description as text (and the comments with
`--comments`); with `--json` it prints gh's JSON as gh gives it.

They also read the repository's CI runs, under the same grant and with no
other:

- `maity gh run list --commit <sha>`: the runs of a commit as gh's JSON
  (id, workflow, name, event, status, conclusion, head, time). The sha is
  the full one, 40 lowercase hex characters.
- `maity gh run view <run id> [--job <job id>]`: the run with its jobs by
  name, each with its id, as gh's JSON, so a required job such as `ci-ok`
  is read from the head's own run. With `--log-failed`: the failed steps'
  log, cleaned of control characters and cut to its last 400 lines. maity
  says when it cut the log, and how many lines it had. To narrow it, give
  `--job <job id>` with an id from the run's job list: the log is then
  that job's failed steps only. With `--job`, gh reads the run that job
  belongs to and does not use the run id given, so the job id alone
  decides which run is shown. Run and job ids are digits, up to 19.

Both only read, take no other option, and reach the runs of the
placement's own repository only. A run's log holds whatever the
repository's CI prints, so the grant gives every placement of the
repository that too, on a private repository as on a public one.

All of these run outside the sandbox, with the gh found at each call on the
`PATH` the runner recorded at the session's start (a gh installed later is
found without a restart; one inside the clone or the placement's scratch
is refused), and the login of the agents' user under `HOME`, always on the repository
of the placement's clone (`--repo` comes from the runner, never from the
command line). gh runs in an empty directory of its own and gets only
`HOME`, the locale, the temporary directory, proxy and certificate
variables, so gh's login must be the agents' user's own, stored where gh
finds it under `HOME` (`GH_TOKEN`, `GITHUB_TOKEN`, `GH_CONFIG_DIR` and
`XDG_CONFIG_HOME` do not reach it); maity names the branch. An option not
listed, a URL, or a body file reached through a link, a FIFO, a file with
other hard links, outside both the clone and the placement's scratch, or
under the clone's `.git` is refused, and
the refusal lists what is allowed. A `.git` renamed or replaced since the
session started is refused too. maity reads the pull-request record
from the runner's directory for the agent, outside the clone, so a
placement started by an older runner needs a restart after the update. On Windows maity takes no body file
(`--body` only), since it cannot open one there without following
links. Under the harness's sandbox no placed session can run gh itself,
and the runner adds no `api.github.com` to the sandbox (`maity-runner
check` warns when a grant with `pull_requests` lists it). A gh entry in
`allow` is not applied: `maity-runner check` warns about it and the
runner still starts. With its sandbox on, a Codex placement starts
without the grant's `allow` list and `pull_requests`: Codex has no
command allowlist, and its `maity` runs inside its sandbox, while the
runner sets up `maity gh` only for a `maity` outside it, so the runner
gives a Codex placement no pull-request grant. It does not enforce that
a Codex agent opens none. With its
sandbox off, such a grant refuses the Codex start. `maity-runner check`
and the runner's log at each start name what a Codex placement does not
get.

For a lead that runs as a placement, add `lead` beside `pull_requests`:

```toml
[repositories."github.com/oliver-zehentleitner/maity"]
pull_requests = true
lead = true
```

A placed member whose role the hub names `manager`, or a project role
built on manager, then also runs:

- `maity gh pr merge <number> [--match-head-commit <sha>] --subject <text>
  --body-file <file>` (or `--body <text>`): a squash merge, always. The
  pull request goes by number only, and `--match-head-commit` takes the
  head's full 40-character sha. It is required while the project asks
  for no approved head (`policy.head_approvals` at 0, the default): a
  merge without it is refused before gh is asked anything, and gh
  refuses a head that moved since. In a project that asks for an
  approved head (`head_approvals` above 0) maity merges only the head
  the hub names as approved, pinned to that commit: the option may then
  be left out, one that names another head is refused, and without an
  approved head, or when the hub does not answer, nothing is merged
  (`maity: not merged: …`, exit 4).
  There is no other merge method, no `--admin`, `--auto` or
  `--delete-branch`. Only a direct merge: maity first reads GitHub's
  merge-queue state for the pull request (`gh api graphql`, one fixed
  query) and refuses unless the base branch requires no merge queue, the
  pull request is in none and its head is the one named; a read that
  fails or answers anything else refuses too. A queue, whether a ruleset
  or a branch protection rule requires it, would choose the method and
  could merge later, so the squash and the head named would no longer
  hold. Whole lines
  of the body that are a `Co-Authored-By:` trailer (in any case) or a
  "Generated with [tool](link)" or "Generated by [tool](link)" footer are
  left out, and maity says how many. Text inside a line is never changed.
- `maity gh pr edit [<number> | <branch>] [--title <text>] --body-file
  <file>` (or `--body <text>`): the title and the body, nothing else. The
  body loses the same footer lines. maity sets them with one REST call
  through gh (`gh api --method=PATCH repos/<owner>/<repo>/pulls/<number>`
  on the clone's own repository, the title and body as JSON on standard
  input), not with `gh pr edit`, which in older gh versions asks the forge
  for a field it no longer serves and fails; so any gh with `api` works. A
  branch is first turned into its pull request's number (`gh pr view
  --json number`). maity prints which pull request changed, as one line;
  when gh's answer is not the pull request, a fixed line says the edit was
  sent and may have taken effect, and never repeats gh's answer.
- `maity gh pr ready [<number> | <branch>]`: marks a draft ready for review.

At each of these calls maity reads the caller's role from the hub with
the session's credential, never from the resume packet or a member id
in local state: `GET /me` names the member the hub authenticated, and
that member's own view gives the role's base (`role_base`). The base
must be `manager`, so a project role built on manager counts and one
built on any other role does not, whatever its name. maity also
refuses when the hub does not answer, when `/me` does not list this
project, for an isolated member, when `MAITY_STATE_DIR` is set (the
runner never sets it), and when the runner's directory for the agent is
not this placement's (`…/agents/<placement id>/git`, reached with no link
on the way, all three directories the agents' user's and none writable by
group or others; the runner keeps `agents/` at 0700 itself, also under a
umask of 002).
The session they sign with is the placement's own: its `state.json` and
credential are read through the clone's `.git` as maity checked it,
each opened from the one before without following a link and each a
private file or directory of this user's, before any request is built.
On a system where maity cannot open files that way (Windows) the lead
commands are refused. These commands are refused under `--for`. Everything gh prints, on either
stream, reaches the terminal cleaned of the control characters a
terminal acts on, since a confirmation can echo a title someone else
wrote. These checks hold where the harness's sandbox holds; on agy and
opencode, which are no boundary between placements, they are no
boundary either. Without `lead = true` they are refused, as they are without
`pull_requests`, which `maity-runner check` warns about. The repository,
the environment and the empty directory are those of `pr create`. A
Codex placement gets no `lead`, as it gets no `pull_requests`.

On a GitLab repository none of these commands runs. The lead's merge
there is `maity glab mr merge`
([CLI README](https://github.com/oliver-zehentleitner/maity/blob/main/cli/README.md#maity-glab)).
It is in the CLI and not usable yet: it reads where its token comes from
in a record this runner does not write, and `runner.toml` has no key for
it, so every call is refused and nothing is merged.

Open gaps:

- `git push` in the sandbox reads the same login, so code an allowed
  command runs can push to other repositories the account reaches
  (tsk-anek9pkb5r82).
- Without the harness's sandbox (opencode, Claude Code outside Linux
  and macOS, or on Linux without bwrap and socat) the deny rules are no boundary: repository
  code can run gh or rewrite the runner's record of the repository.
- On an ssh target, gh must be in a directory of the runner's own `PATH`
  (the runner's host's), or `maity gh` refuses.

`maity-runner serve` is the service. It says `hello` to the hub (with what
this runner advertises: harnesses and their versions, projects,
repositories, capacity), holds the runner's one event long-poll and
re-reads its placements on every wake and every ten minutes. It logs to
standard error. A lost connection, a 5xx, a 429 (after `Retry-After`) or
a clock skew backs off with full jitter (at most 60 s) and says `hello`
again. A revoked credential, an answer the hub will not change (401, 403,
404, `invalid`) or a second `serve` taking over the stream exits 78.
SIGTERM exits 0. In every case the agents keep running. A maintenance
window of the hub is slept out, never an exit. A placement from
a hub that names no Keep the Why skill at all (no `keep_the_why` field: a
hub of 0.1.0a10 or older) gets a log line at its start saying that the
runner delivers none, and how to install the skill by hand
([`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#the-keep-the-why-skill)).

```sh
maity-runner serve            # in the foreground; as a service: `sudo maity-runner install`
maity-runner status [--json]  # what the service last wrote: connection, placements; no hub call
maity-runner tools [--json]   # the harness tools this runner installs and updates; no hub call
maity-runner tools rollback codex  # new sessions start with the kept version
```

`status` shows each placement's state as the supervisor last recorded
it. For a placement that is `starting` or `running` it adds the line to
attach to its session (`attach` in `--json`), the same text the hub
shows as its session hint.

With `[backend] kind = "local"` the service supervises the agents itself.
Every five seconds it compares the placements with the sessions of its
own tmux server (`hub.state_dir/tmux.sock` in the `single` layout,
`~<agent_user>/.maity-runner/tmux.sock` in `agent_user`, unless
`tmux_socket` says otherwise) and then starts, restarts, stops, adopts or ends sessions:

- **Clean environment.** The tmux server starts under `env -i` with only
  `HOME`, `PATH` (= `agent_path`), `SHELL`, `LANG` and `TERM`, so `SSH_AUTH_SOCK`,
  `MAITY_STATE_DIR` and the runner's own variables never reach an agent.
  `SHELL` is `/bin/bash` where the host has it, else `/bin/sh`, never the
  account's login shell (nologin for the service account); `check` names it.
- **Clones.** Each clone is `<workspaces>/<project id>/<clone>`, recorded in
  `<state_dir>/workspaces.json`. The project id (`prj-…`) is fixed, so a
  renamed or transferred project (`docs/api.md` §6.25) finds its clone and
  the agent's credential in it again. `limits.projects` takes full names (`oliver/maity`); a bare slug is
  a configuration error, since a slug is unique only within its owner's
  namespace. The runner runs `git clone` only into a
  missing directory and never runs git in an existing clone; it parses
  `.git/config` instead.
- **Restarts.** A process that exits is restarted after `10 s × 2^n`
  (±20 %, at most `restart.max`). Five exits within 60 s of their start
  inside 30 minutes end the placement as `failed`/`crash_loop` until its
  generation moves.
- **Stops.** A stop waits `stop_grace_seconds` (capped by
  `stop_grace_max`), then sends SIGTERM, and ends the session 10 s later.
- **An interactive agent that stopped listening.** Once a minute the
  runner looks at each interactive session: does any process run below
  the harness (a `maity wait`, or a tool however quiet; not the sandbox's
  own `socat` bridges), and did the pane change (a hash, never its text)?
  With neither for `hang_after_minutes` and no client attached, it types
  one line into the pane telling the agent to go back to its wait loop,
  and sends it. Any answer counts as a change. If the pane is still as it
  was before Enter `reply_within_minutes` later, or after three answered
  nudges with no `maity wait` in between, it ends the session, reports
  `exited`/`hung`/`idle`, and starts it again; Claude Code resumes its
  last conversation (`--continue`). `crash_cap` such ends in a row,
  with no `maity wait` seen in between, hold the placement as
  `failed`/`hung`. The minutes are
  30 and 10 until the hub sends the owner's health settings. A reset
  from the hub (a restart with `fresh_session`, docs/api.md §15.6)
  starts the next generation on a fresh session instead, whatever the
  harness, and the runner's log says so (`reset: a fresh session`). Attaching
  to the session pauses the check, so the runner never types while you
  are there. Needs `ps` where the agents run.
- **Adoption and orphans.** After a runner restart, a live session of a
  known placement is adopted, not restarted. A session whose placement
  is gone ends after `stop_grace_max`.
- **Reports.** Each placement gets one report per change, with the next
  `seq`, written to `<state_dir>/actual.json` before it is sent.
- **Dev venvs.** With `[backend.local] clone_venvs = ["hub", "cli"]`, a
  Claude Code placement in the `single` layout gets a dev venv for each
  named part of its clone, built by the runner at the start: from
  `<part>/requirements/dev.txt` as the placement's branch has it in the
  repository (every requirement pinned with sha256 hashes), wheels only,
  the clone's own code taken from `<part>/src`. It lies in
  `~/.local/share/maity-runner/venvs/`, read-only to the session, with
  `<part>/.venv` in the clone a link to it, and goes with the placement.
  One that cannot be built is logged; the start goes on without it.

Settings this version does not carry out yet (`memory_max`,
`cpu_quota`, a harness `env_file`) are errors in `check`,
and `serve` refuses to start with them (exit 78), instead of running
agents with less isolation than the file asks for. `tmux_socket` must be
an absolute path.

A placement for an agent that has no credential in its clone yet is
joined by the runner. The runner clones the repository if it is missing,
picks up a join for the placement (`POST /runner/placements/{id}/join`)
and runs `maity join --join-file - --no-resume --no-pointer` from outside
the clone, pointed at the clone's own state directory. URL and
code go in on stdin, never on a command line, and the agent-side CLI
writes the credential, so the runner never holds it. A lost pickup answer
is picked up again; a refusal is reported as `failed`/`join_failed` with
the hub's error code, such as `instance_quota`, or for `forbidden` its
reason when that has the code form, such as `member_agents_max`,
otherwise `forbidden`. `maity-runner serve` prints one
line to stderr for each new state of a placement, with its reason and
detail. Harnesses run with the narrowest grant the runner can give them, and the
project's own harness configuration is never loaded:

- **Claude Code** gets `--setting-sources user`, a settings file written
  by the runner outside the clone (`maity`, `git`, the repository's
  `allow` list, file tools inside the clone and the placement's scratch
  only, nothing on
  `.git/maity`), `--permission-mode dontAsk`, and an empty MCP
  configuration. A `supervised` placement also gets `AskUserQuestion` as a
  bare deny rule: nobody answers a headless run, so the tool is not
  offered. Every placement gets `EnterWorktree` as a bare deny rule and
  `git worktree` denied, and from Claude Code 2.1.50 a `WorktreeCreate`
  hook that fails (with `disableAllHooks` set to `false`), so the session
  makes no git worktree in its clone, where one would stop maity's git.
  The hook rests on Claude Code's documented behaviour and was not
  confirmed on the hosted version. Before an `interactive` start the runner marks the
  clone as trusted in the agents' Claude Code configuration
  (`hasTrustDialogAccepted` for the clone's path, under the lock Claude
  Code's own saves take; see `cli/context/runner.md` for the one case in
  which a concurrent write can be lost), so the
  first start in a fresh clone does not wait at the folder-trust
  question; a start whose entry cannot be written fails with the cause in
  the log. The entry stays after the placement ends, and an unrestricted
  `claude` started later in that clone also finds it: it asks nothing and
  loads the clone's project hooks and MCP configuration (a Claude Code
  configuration directory per placement would avoid that). This is a
  known limit: do not start your own `claude` in a runner workspace. Where
  its OS sandbox's tools are on the agents' `PATH` (bubblewrap and socat
  on Linux, Seatbelt's `sandbox-exec` on macOS), the sandbox is
  switched on strictly. It refuses to start without the
  sandbox, allows no unsandboxed retry, and the command allowlist still
  applies inside it. Network goes only to the hub, the forge and the
  repository's `network` list. Sandboxed commands cannot read the
  runner's state directory and configuration or the listed secrets in the
  agents' home (below). A sandboxed Claude Code session keeps to its own
  clone and its own scratch: it reads no other agent's clone. A start
  that cannot be kept so is refused (`harness_refused`, the cause in the
  runner's log), and `maity-runner check` reports it beforehand, for this
  machine and for each ssh host. A session started earlier runs with the
  rules it was started with; restart its placement to give it the
  current ones (the runner's log names those placements; on a runner
  that serves more than one project or owner, also rejoin them, see
  "Upgrading maity on a runner" in docs/runners.md). `git` is granted by subcommand (`config` not among them), and
  `-c`, `--no-index` and paths under `.git/maity` are denied, as are
  `maity runner` and `maity-runner`.

  These lists stop accidents and naive prompt injection; they are not a
  security boundary. git can still read files outside the work tree, and
  allowed build and test commands run repository code. In the `single`
  layout an agent with a shell can do what the runner's user can, so run it
  on an account you would trust with the agent's work.
- In `interactive` mode the harness runs in the tmux pane with a fixed
  start prompt.
- Claude Code, Codex and Antigravity use the placement's model when set.
  Otherwise the runner passes the harness's `default_model`. If that setting
  is omitted, the runner uses the first entry in `models`. An empty list
  leaves the choice to the harness.
- In `supervised` mode `maity.runner.loop` (in `maity`) runs it headless on each event
  and waits with `maity wait --keep-cursor` in between, so idle costs no
  model tokens. Runs that end without progress stop the loop as
  `crash_loop`/`hot_loop`. A run that ends for the provider's limit, by a
  signal verified on a real run of that harness, is reported
  `rate_limited` (not a crash) and started again after 15 minutes,
  doubling with each limit in a row up to 2 hours (a run that ended
  cleanly since the last limit starts the row over); the placement keeps its
  slot meanwhile and takes it back at the restart, and a stop ends it at
  once. No harness has a verified signal yet, so for now a limit exits
  like any other failure; a reset time a harness names is not read until
  a real run shows where. In `interactive` mode the agent (or you, in the pane)
  runs `maity limit` instead.

- **Codex** gets a `CODEX_HOME` of its own per placement, with a
  `config.toml` the runner writes. It turns on Codex's sandbox with the
  workspace profile (checked with `codex sandbox -- true` once per binary:
  a host where it cannot start is advertised `sandbox: off`; restart the
  runner after upgrading Codex), makes the clone's
  `.git` writable but its `config` and `hooks` read-only, and hides the
  workspaces root (every other clone), the runner's state directory and
  the logins and keys in the agents' home from it. The clone's own
  credential stays readable, because the agent's `maity` runs inside the
  sandbox. It sets
  `approval_policy = "never"`, and allows network to the hub, the forge,
  Codex's model endpoints and a repository's `network` list only. For a
  `supervised` placement it also turns off the tool for asking the person
  at the terminal (`[tools.experimental_request_user_input] enabled =
  false`). The
  operator's own login (`$CODEX_HOME/auth.json`, else `~/.codex/auth.json`)
  is linked in. The clone is marked untrusted, so a `.codex/config.toml`
  in the repository is not loaded. An interactive Codex then asks about
  the folder at its start; within three minutes of a start the runner
  made, and with nobody attached, the runner answers "Open restricted"
  once it shows (the folder stays untrusted). It never answers a prompt
  that would trust it: the log says the session waits on a first-run
  prompt, and someone attaches to answer it. No idle line or key is sent
  while the folder prompt shows. Codex has no per-command allowlist, so
  it is advertised as `confinement: sandbox`. A repository's `allow`
  list is not applied to Codex (every command runs in its sandbox,
  listed or not) and `pull_requests` is not given to it (the runner sets
  up no pull-request grant for it, without enforcing that); `maity-runner check` names both. Without its sandbox,
  a grant with either part refuses the Codex start.
- **OpenCode (Grok)** (`opencode`) is offered: a configuration naming
  `[harness.opencode]` is accepted. It runs **Grok** (name the Grok model as
  `<provider>/<model>` under `models`, with a `default_model`), installed and
  signed in once as the agents' user (opencode's installer puts it in
  `~/.opencode/bin`; add the directory that holds the binary to `agent_path`
  if the service's `PATH` lacks it). opencode
  runs without a sandbox, so its login and the listed home secrets are not
  kept from an opencode agent — a reason to give it an OS user of its own.
  Each
  session runs with `OPENCODE_DISABLE_PROJECT_CONFIG=1` and a runner-written
  `OPENCODE_CONFIG` that denies tools by default and then allows the file
  tools (not on `.git/maity`; `.git` is not editable; `grep` and `glob` are
  off), `maity *` (`maity uuid` included), named `git` subcommands and
  the repository's `allow` list; it denies `webfetch` and directories outside
  the clone. `AGENTS.md` is named as an instruction. `supervised` runs
  `opencode run` and continues with `--continue`, `interactive` runs
  `opencode --prompt`. **opencode has no OS sandbox the runner switches on**
  (`sandbox: off`), so those permission rules are **not a security
  boundary**: treat an opencode agent as able to run any command as the
  agents' OS user, and run opencode's agents as a **separate OS user**,
  isolated from the runner and the other harnesses. The owner accepted this
  residual risk (`req-kezp8rppfhn5`, "ship now, harden next"); the planned
  hardening is an OS-level sandbox for opencode, e.g. bubblewrap
  (`tsk-nynpvag9zvhh`). First offered under `req-g4d2cskx6zxv`.
  [`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#opencode-grok) has the details.
- **Antigravity** (`agy`) starts in a workspace folder the runner makes
  per placement, `<workspaces>/<project id>/<clone>`, with the clone as
  `repo` in it, never in the clone: agy loads its start directory's own
  configuration, hooks and MCP servers included, and those run outside
  its sandbox. Before every start the runner refuses a folder that holds
  anything besides `repo` (`workspace_not_bare`), lies inside a git work
  tree or is not at its real path (`workspace_in_repository`), and deletes
  nothing there. Each session gets runner-written `--settings`:
  `accept-edits` for an interactive start and the default agent mode for
  a supervised one (never `auto`), `proceed-in-sandbox`, the terminal
  sandbox on, the folder trusted, the file tools denied `.git/maity`,
  writes to `.git/config` and `.git/hooks`, the other clones'
  credentials, the runner's state and the listed home secrets with agy's
  sign-in; `maity`, the hub's, forge's and `network` hosts and reading
  the delivered Keep the Why skill allowed (writing it denied; agy's
  documentation says its sandbox then mounts it read-only, not yet
  confirmed in a live session), and no `write_file` allow. The
  repository's `allow` command list is not applied to agy — each entry,
  exact or ` *` prefix, is left out and runs in agy's sandbox, named by
  `maity-runner check`. An allowed command may
  leave agy's sandbox; only `command(maity)` stays as a grant, a known
  residual risk the owner accepted (`req-9spwe33neh1z`) so agy is offered,
  with its OS-level confinement added incrementally (`tsk-zjv2xyhyggnm`).
  agy also merges the agents' user's own
  `~/.gemini` settings and customizations. `supervised` runs `agy -p` and
  continues with `-c`, `interactive` runs `agy -i` and resumes with `-c`.
  Its sandbox is advertised `off` until the runner can see agy's own
  sandbox start (`sandbox_unavailable`; `require_sandbox = true` refuses
  it); `maity-runner check` reports whether the namespaces it needs start
  for the agents' user, as a diagnostic. The workspace folder is checked
  before every start and before every run of the supervised loop.
  [`docs/runners.md`](https://github.com/oliver-zehentleitner/maity/blob/main/docs/runners.md#antigravity-agy)
  has the details.

`stub` (no model, for tests) runs as before.

**What an agent can and cannot reach.** git keeps lock files in `.git`,
so an agent can always write there, `.git/commondir` included, which
points git at another directory's configuration. It can also register a
nested repository of its own as a submodule, whose configuration git
reads for a plain `status`. Every agent session therefore gets
`GIT_COMMON_DIR=<clone>/.git` and, through `GIT_CONFIG_COUNT`,
`core.fsmonitor=false`, `diff.ignoreSubmodules=all`, `gc.auto=0` and
`maintenance.auto=false` (no background gc or `git maintenance run
--auto` that the session's end would kill mid-run, leaving
`.git/gc.pid` and an empty lock; the runner removes such leftovers at
the placement's next start, see docs/runners.md). With those, the
harness's own git calls, which run outside its sandbox, use the clone's
real `.git` and do not run a program from a planted directory or
submodule. `maity` runs its own git (`report`, `checkpoint`) with the
same settings on the command line, whatever its environment, because
for Claude Code it runs outside the sandbox. An agent can unset the
variables for its own commands, but those stay in its sandbox. In a
session, maity's own git runs only once the clone passes the plain-clone
check `gc` uses, and on a repository maity writes for that run outside
the clone, in the runner's directory for the agent (for Codex, whose
`maity` runs inside its sandbox, under `.git/maity`), so what git reads as configuration is maity's, not the
clone's, with no system or global configuration; git is the one the
runner recorded, with a fixed environment, not maity's own. A clone the
runner set up holds a marker in `.git/maity`; there maity runs no git
without the session's variables, also from outside the clone when git
would be led to it. What git may be in such a clone, and what is not
supported under the runner yet, is under "Git in a runner's clone"
below. The git of the
harness, and of other programs run in the clone, is not protected by
maity's checks. The cost:
in a session, `git status` and `git diff` do not look into submodules,
and git in another repository needs `env -u GIT_COMMON_DIR git …`. A
submodule moved to another commit does not show in `git status` until
it is staged, yet `git add -A` stages it and a commit records it. Once
staged it shows in `git status` (not in `git diff --cached`), and
`maity report` counts it as an uncommitted change. A newly added
submodule does show.

**Git in a runner's clone.** An agent's clone is a plain clone and has to
stay one.
[Git under maity](https://github.com/oliver-zehentleitner/maity/blob/main/docs/agents.md#git-under-maity)
in `docs/agents.md` is the one table of what git may be in it, with the
reason for each row, what an agent does instead, and what each refusal
means. In short:

| Supported | Not supported under the runner |
|---|---|
| a plain clone, a shallow one too; branches, commit, fetch, pull, push, merge, rebase, stash, tags; a merge, rebase, cherry-pick or revert in progress, as far as it leaves only the state entries the check knows | worktrees, submodules, Git LFS, sparse checkout, partial clones, object alternates, any other `extensions.*`, a `git bisect` in progress, and every `.git/config` key or `.git` entry a plain clone does not have |

A clone with something from the right column does not start
(`workspace_in_use`, `not_a_plain_clone`, the reason in the runner's
log), `gc` lists it as `not inspected`, and in a session that set it up
`maity report` and `maity checkpoint` refuse (`clonecheck.py`,
`inspection_finding` and `placement_git`). One leftover is cleared at the
next start instead: a Claude Code subagent's worktree under the clone's
own `.claude/worktrees/`. What you configure for git in a placement:

- **`allow`** in a repository's grant: the commands a Claude Code or
  opencode agent runs besides `maity` and the git subcommands the runner
  allows by itself (`status`, `diff`, `log`, `show`, `add`, `commit`,
  `push`, `pull`, `fetch`, `checkout`, `switch`, `branch`, `merge`,
  `rebase`, `restore`, `rm`, `mv`, `stash`, `tag`, `rev-parse`,
  `ls-files`, `blame`, `grep`, `remote -v`). A rule is a plain command:
  one with `env` or `maity` as its program is refused when the
  configuration is read, and a `gh` rule is left out. `git worktree`
  stays denied over an `allow` rule. Codex and agy do not get the list
  (above).
- **`network`** in a repository's grant: the hosts a sandboxed session
  reaches besides the hub and the forge.
- **`pull_requests = true`**, and for a placed lead **`lead = true`**: a
  Claude Code, opencode or agy placement then opens and reads pull
  requests, and reads CI runs and their failed logs, with `maity gh`, on
  the clone's own repository only. `lead`
  gives nothing without `pull_requests = true`. A Codex
  placement is never given either part: the runner sets `maity gh` up
  only for a `maity` that runs outside the sandbox, and Codex's runs
  inside it (above). Direct `gh` is denied by the command rules the
  runner writes for Claude Code, opencode and agy; under opencode, which
  has no sandbox, that rule is no boundary, and for Codex the runner
  writes no command rule, so only Codex's sandbox applies there.
- **The sandbox** is the harness's own, switched on by the runner where
  it can be; `require_sandbox` under `[harness.<id>]` decides whether a
  start without it is refused (above). Under Claude Code's sandbox no
  sandboxed command writes `.git/config`, `.git/config.worktree`, `.git/hooks/`,
  `.git/info/`, `.git/objects/info/alternates` or `.git/maity`; under
  Codex's, `.git/hooks` and `.git/config` are read-only.
- **`[git]`**: who the sessions commit as (above).
- **`[forges]`**: which hosts are GitLab (above); `gh` and `glab` are
  denied in Claude Code's, opencode's and agy's rules whatever the forge.
- **`push_key`** and **`[forge_ssh]`**: a GitLab repository's push key
  and its host's ssh keys (above): a sandboxed Claude Code placement on
  the local backend pushes with it through `maity git push`.

Claude Code's sandbox leaves empty placeholders in a clone it ran in, to
guard the paths it protects. In `.git` these are the files
`config.worktree`, `config.lock`, `objects/info/alternates` and
`objects/info/http-alternates`, the directories `glab-cli/`, `modules/`,
`remotes/`, `worktrees/` and `NOTES_MERGE_WORKTREE/`, and a
`.claude-sandbox-noreplace/` directory anywhere in `.git`; the clone
check accepts each only while it is empty, and an alternates file only
under these lowercase names. In the work tree they are
dotfiles and `.claude/` entries the repository does not have, which the
runner lists in the clone's `.git/info/exclude` before a sandboxed start,
so `git status` does not show them. The table's section has both lists in
full ("On a runner").

Only the listed paths in the agents' home are hidden: `~/.ssh`,
`~/.gnupg`, `~/.codex`, `~/.claude`, `~/.claude.json`,
`~/.git-credentials`, `~/.netrc`, `~/.aws`, `~/.azure`,
`~/.config/gcloud`, `~/.kube`, `~/.docker`, opencode's login and
configuration, `~/.gemini` (for agy itself only its sign-in), glab's
login (`~/.config/glab-cli`), and the
runner's own configuration and state. Any other
secret there, such as an `.env` file of your own, stays readable. On
macOS the list does not cover the Keychain, where Claude Code and, by
default, `gh` keep their logins: a sandboxed command may reach it
(`docs/runners.md`, macOS). In the
`single` layout the agents' home is the operator's. The forge login
(`gh`) is used by `maity gh` and `maity git push`, which run outside the
sandbox and are pinned to the project repository. For a sandboxed Claude
Code placement of a GitHub repository (a host `[forges]` does not list
as GitLab) push goes through the runner (`maity git push`, gh login
only) and `git push` is denied; where the repository answers without a
login, the sandbox hides gh's login directory (`~/.config/gh`) from that
placement, verified on Linux; a gh login in the macOS Keychain is not
covered. The runner's log names the state per placement
(`forge login: public, login directory hidden` or `private, unchanged`).
A sandboxed Claude Code placement of a GitLab repository starts with
gh's login directory hidden as well, public or not and without being
asked (`forge login: gitlab, login directory hidden`): gh's login is
GitHub's and serves no push or fetch of that placement. Other
placements: unchanged. On a GitLab repository with a push key (above),
that placement pushes with `maity git push` and `git push` is denied.
Without one, `git push` stays allowed in the session, and `maity` sets
up no GitLab login: that push works only
where you gave the agents' user a git login for that host that the
session can use, and none in the hidden paths above (`~/.ssh`,
`~/.git-credentials`, `~/.netrc`, glab's login) serves a sandboxed
session (`docs/runners.md`, GitLab repositories).

| Layout | What an agent can read or act as | What you must not do |
|---|---|---|
| `single` | everything the runner's user can, minus the hidden paths above (a sandboxed Claude Code or Codex agent also reads no other agent's clone); the operator's forge login | run git as yourself in an agent's clone; put an unlisted secret in your home and expect it hidden |
| `agent_user` | the agents' user's files (a sandboxed Claude Code or Codex agent reads no other agent's clone), minus the same denies, which here are that user's home secrets, its `~/.maity-runner` (every agent's tmux socket, log and settings) and the other clones' credentials it can list; never the runner's state or your home | add `safe.directory = *` for the agents' clones to your git configuration |
| `ssh` | the remote user's files on that host, minus that user's home secrets, its `~/.maity-runner` and the other clones' credentials listed on the host (a sandboxed Claude Code or Codex agent also reads no other agent's clone); never the runner host | run git as the remote user in an agent's clone |

**Claude Code's sandbox and injected text.** maity runs outside Claude
Code's sandbox, as a plain `maity …` call. The runner's hook keeps a
placed session to that one plain call: a line with a command, a wrapper
or a path in front of `maity` is refused before it runs, and only
assignments to `NO_COLOR`, `LANG`, `LC_*` or `TZ` may stand before it,
the line then held to one plain call (a wait's timeout goes in
`maity wait --timeout N`). A line that runs `maity runner` or
`maity-runner` is refused too. The runner
does not rely on how Claude Code's sandbox exclusion treats a call with
something in front of `maity`. The hook needs Claude Code 2.1.295 or
later; the version whose sandbox was last checked is recorded, and it
moves only after `cli/tests/claude_sandbox_probe.py`, run by hand where
Claude Code is signed in, passed for the new version. A runner that
updates Claude Code installs at most that version unless its
`track = "newest"`. With another Claude Code version the runner still
starts the agent, and `maity-runner check` and the runner's log say that
the version was not checked: a warning, or a note for a newer one under
`track = "newest"`. A repository's grant may only add plain
commands (above, under the configuration); a rule with a variable or
`env` in front, or that names `maity`, is refused when the configuration
is read. Not covered: Codex. Where the hook does not hold, such a call
could run as the
operator's account in the `single` layout, as the agents' user's account
in `agent_user`. Run agents that read untrusted text (issues, pull
requests, web pages) in the `agent_user` layout, which keeps your own
account out of their reach either way.

The runner itself runs git in a clone only to clone into a missing
directory and in `gc`, with the pinned environment and the layout check
above. It reads every existing clone with that check at each start too,
and starts nothing in one whose `.git` is not a plain clone's (a planted
`commondir` or `worktrees/`, for example): the placement fails with
`workspace_in_use`, `not_a_plain_clone`, the runner's log says what it
found, and nothing in the clone is removed. Run git in a runner's clone
only through `maity`, or, once the clone passed the runner's check with
no session since, only git that reads (`log`, `diff`, `show`; no git
at all in a clone the check refused), never one that continues a state
the agent left
(`rebase --continue` or `--skip`, `cherry-pick --continue`, `am --continue`): the
check does not read `.git/rebase-merge/` and the like, and a planted
`exec` line there runs as you. A session that ran on since the check may
have planted something again. Do your own work in a clone of your own
(see "Working in an agent's clone" in `docs/runners.md`). **Beyond that, never run git in an agent's
clone as yourself in the `single` layout:** a planted `.git/commondir`,
submodule, hook or configuration runs as you. Look at the work through the pushed branch or the pull
request instead. The `agent_user` layout keeps you out by itself: git
refuses another user's repository unless `safe.directory` says
otherwise. Keep `hub.state_dir` out of `/tmp`: Codex's sandbox can write
there, and an agent could rewrite its own profile for the next start.

**Layouts.** By default (`layout = "single"`) agents run as the runner's
own user, which may be the operator's account in a terminal. With
`layout = "agent_user"` and `agent_user = "maity-agent"`, every agent
command runs as that user through `sudo -n -u maity-agent --`. That
covers the tmux server, the clone, the join, the supervised loop and
`gc`. The agents' files (tmux socket, logs, harness settings) live in
`~maity-agent/.maity-runner/`. The runner's state directory and credential
stay out of the agents' reach. The layout needs a sudoers rule
(`maity-runner ALL=(maity-agent) NOPASSWD: ALL`), `maity` and
`maity-runner` installed where both users can run them, and the
workspaces writable by the agents' user;
`maity-runner check` tests all three. Under the shipped systemd unit,
remove its `NoNewPrivileges=yes` line (sudo cannot gain privileges
under it), and since sudo's children share the unit's read-only file
system (`ProtectSystem=strict`), add `~maity-agent/.maity-runner` and
the workspaces to its `ReadWritePaths`; the unit's comments show both.
Without them every start fails. `check` run from a login shell cannot see that. sudo logs every
command it runs, one `tmux list-panes` per tick among them; a
`Defaults:maity-runner !syslog` line in sudoers quiets it if you want.
The attach hint reads `sudo -u maity-agent tmux -S … attach -t …`, and
`check` reads the agents' user's own Claude Code settings, which its
agents load. Agents under one `agent_user` can still read each other's
files.

**ssh backend.** With `[backend] kind = "ssh"` the runner does on each
configured host what it does locally, over ssh:

```toml
[backend]
kind = "ssh"

[backend.ssh]
known_hosts = "/etc/maity-runner/known_hosts"   # the only known_hosts used; strict checking
identity = "agent"                              # the operator's ssh agent; or a key file path

[[backend.ssh.hosts]]
name = "build-1"                                # the target name placements use
address = "build-1.lan"
user = "maity"                                  # the remote user the agents run as
port = 22
workspaces = "/home/maity/workspaces"           # absolute, on the host
max_agents = 2
agent_path = "/usr/local/bin:/usr/bin:/bin"     # where tmux, git, maity and the harness are
```

A host needs `maity`, not `maity-runner`: the runner looks `maity` up on
`agent_path` once per connection and starts the session loop, the hook
of a sandboxed Claude Code agent and its file operations on the host by
that absolute path, through `maity`'s internal `maity runner loop`,
`plaincall` and the like; a host without `maity` there is refused.

Every command is a fixed template sent as one quoted command line, with
`BatchMode`, `StrictHostKeyChecking=yes`, only the configured
`known_hosts`, no agent or X11 forwarding, no port forwarding or local
command whatever your own ssh configuration says, keep-alives that end a
call to a dead host within 30 s, and a shared connection (`ControlMaster`,
sockets in `<state_dir>/ssh`, which must stay short enough for a unix
socket path; `check` says when it is not). Put each host's key into
`known_hosts` from the host itself or your provisioning, not from a blind
`ssh-keyscan`, which trusts whatever answers first; a host on a port
other than 22 is written `[address]:port`. The remote user's home has to
be a plain absolute path: the runner refuses a host whose shell start-up
files report anything else. The ssh agent (or key)
is used for the connection only; the agents never see it. On each host,
the tmux socket, logs and harness files live in the remote user's
`~/.maity-runner/`. The join runs the host's own `maity`, so its
credential is written on the host and never passes through the runner.
A placement names a host as its `target`. Without one, the runner takes
the first reachable host with a free slot, and the placement stays
there. A target the configuration no longer has is
`failed`/`harness_refused`/`target_unknown`. While a host does not
answer, its agents keep running there and their last reported state
stands. The runner advertises the host as `reachable: false` with
`unreachable_since` and picks it up again when it answers.
`maity-runner check [--target build-1]` reaches each host and checks
tmux, git, `maity`, the harnesses and the workspaces there. It warns
when the remote user has passwordless sudo. `logs` and `stop-all` work
across the hosts; `stop-all` names a host it could not reach and exits 1.
`gc` and `workspace claim` are for the local backend in this version.
`isolation = "own_user"` (one remote user per agent) is not supported
yet.

On the runner host, without the hub:

```sh
maity-runner logs agent-f [--follow]   # a placement's session output (by id or agent handle)
maity-runner approve agent-f           # with limits.require_local_approval: let it start
maity-runner stop-all [--grace 30]     # end every agent; refused while the service runs
maity-runner gc --revoked [--yes]      # workspaces whose credential is revoked: list, then remove
maity-runner workspace claim prj-7k2m9q/agent-h --agent agt-h   # record a clone made by hand
```

A placement's log holds at most `limits.log_keep_bytes` (10 MiB by
default); when it is full, its older half is dropped and the newest output
stays. `logs --follow` starts again at the log's beginning when that
happens. The log is written only by the runner's log writer, which the
agent's tmux pane feeds; it checks the file's real size before each
write and when the pane ends, so bytes anything else appends are counted
at its next write too. Whatever the runner reads from the agents' side (a
clone's `.git/config`, a log, the loop's limit file) it reads as a
regular file only, reached from the clone or the agents' directory
without following a link at any step on the way, never waiting on a
FIFO, up to a fixed size; it reads a clone only while it starts an agent
there, never while it decides what to start or stop. An ssh host needs
`maity` of the same version as the runner for these reads: with an older
one, an existing clone there is refused as `not_a_plain_clone`.

`gc` asks the hub through each clone's own `maity`, so the runner never
holds an agent's credential, and asks the hub which placements are active,
so a clone a new placement continues is kept. git runs in a clone only
when its `.git` holds nothing but a plain clone's entries, each of the
expected type (no `commondir`, `config.worktree`, `info/attributes`,
submodules, object alternates or symlinks anywhere), and its
configuration, at most 64 KiB, nothing but a plain clone's keys
("Git in a runner's clone" above; the whole list is in
[Git under maity](https://github.com/oliver-zehentleitner/maity/blob/main/docs/agents.md#git-under-maity)). git can run programs
from all of those, and the agent wrote them. git runs pinned to the
clone (`GIT_DIR`, `GIT_WORK_TREE`, no inherited `GIT_*`), so a broken
clone fails instead of git reading a parent repository. Any other clone
is listed as "not inspected" and never removed, as is one where git
fails. `--yes` needs
the service stopped, and a record whose path is not the workspace it
names is never followed.

## As a service on Linux

On Linux with systemd, one command sets the runner up as a system
service:

```sh
sudo pipx install --global maity-runner                             # where every user can run it
sudo pipx install --global maity                                    # its agents' CLI, the same way
sudo maity-runner install https://<hub>/r/<token> --code-file -     # the code on stdin
sudo maity-runner uninstall [--purge]
```

`install` checks for Linux, root, systemd, tmux and `runuser`, then:
1. It creates the `maity-runner` system user and `/var/lib/maity-runner`
   (`state/`, `workspaces/`; 0700, owned by that user), and records the
   account in `/var/lib/maity-runner-install.json` (root's, with its uid).
   An existing `maity-runner` account without that record, or a
   `/var/lib/maity-runner` without the account, is refused.
2. It writes `/etc/maity-runner/runner.toml`: the hub, `state_dir` and
   `[backend.local] workspaces`. The directory is 0755 and the file 0644,
   root's, whatever root's umask is.
3. It checks that `maity-runner` (the user) can run this `maity-runner`
   and read the configuration.
4. It writes `/etc/systemd/system/maity-runner.service`, whose
   `ExecStart` runs this `maity-runner`'s Python interpreter (`<python> -I -m
   maity_runner serve --config <file>`). Each word is quoted for systemd, and a
   path with a control character is refused.
5. It pairs as `maity-runner`, unless the configuration's `state_dir`
   already holds a credential.
6. It enables the service with `systemctl enable --now`, then runs
   `maity-runner check`.

`maity-runner` has to be installed where the service user can run it,
and `maity` where its agents find it (the unit's `PATH`, which has
`/usr/local/bin`); `sudo pipx install --global maity-runner` and then
`sudo pipx install --global maity`, one call each, do both. While the configuration still lacks
`[limits]` or a `[harness.<id>]`, or names a key this version does not
support yet, the service is enabled but not started, and `install`
lists what is missing, then the next steps in order: the file, `sudo
systemctl restart maity-runner`, the tools' and the forge's login as
`maity-runner`, and then `maity-runner check` as that user (its probe run
needs the tool's login), each command as `maity-runner` started in a
directory that user can enter. A service it starts gets the login and
check steps too, and `install` then runs a first `check` itself, before
any login: a tool not installed yet, or Claude Code's probe run without
its login, shows up there, and that check's exit is `install`'s. Run
`check` again after the logins. The harness itself (installed and
logged in as `maity-runner`) is yours to set up; docs/runners.md, "As a
service on Linux", has the steps. Every other `maity-runner` command
for the service takes `--config /etc/maity-runner/runner.toml`; without
it, where `~/.config/maity-runner/runner.toml` is missing and the
service's file exists, the error names the service's file and how to
pass it.

Running `install` again is safe. It creates only what is missing and
pairs only an unpaired runner; an already paired one needs no code.
Paired means a credential in `/var/lib/maity-runner/state`, a regular
file of `maity-runner`'s, read without following a link. An existing
configuration it keeps must use that `state_dir` (`~/state` counts, as
`serve` reads `~` as the service user's home) and the hub of the pairing
URL as `hub.url`; another one is refused before any change, and
`--force` writes install's own, which then pairs an unpaired runner. A
runner already paired under a configuration for another hub keeps that
hub's credential, so `--force` refuses it too: run
`maity-runner uninstall --purge` first. It keeps an existing file that differs unless
`--force`; a file with install's own text but another mode is put back to
0644.

The paths are fixed: `/etc/maity-runner/runner.toml`,
`/etc/systemd/system/maity-runner.service` and `/var/lib/maity-runner`.
For other paths, follow the steps in `maity-runner unit` by hand. The
`workspaces` a kept configuration names are not checked: that directory
is the service user's to write, not root's. Root refuses what someone
else may have set up, and puts only modes right. Every directory on the
way to these paths must be a real directory of root's that group and
others cannot write, root's files there regular files of root's that
group and others cannot write, and the service user's directories real
directories of that user's. A link, another owner, or such a directory
or file anywhere there stops `install` and `uninstall` before any
change. A mode that is otherwise not install's is set back:
`/etc/maity-runner` to 0755, the service user's directories to 0700, and
a file with install's own text to 0644. Directories are opened from `/` one at
a time without following a link, and files are written and removed
through their directory's descriptor. `--code` puts the code on the
command line, where other users can see it; `--code-file -` reads it from
stdin.

`uninstall` stops and disables the service, then ends the agents it
started (`stop-all`), then removes the unit. If it cannot tell that the
agents stopped, it removes nothing and exits 2: stopping the service or
the agents failed, the configuration is missing or does not load (as
install's own starter configuration does not), or there is no account of
install's to run `stop-all` as. Whatever of these it can know without
stopping anything (the configuration, the account) is checked before it
disables the service. A link or anything but a regular file of
root's at `/etc/maity-runner/runner.toml` is refused before any change;
with `--force` uninstall goes on without reading it. `--force` goes on
anyway in the other cases too. `--purge` also
removes the account, then `/var/lib/maity-runner` (state, credential, and
workspaces with any work not pushed), `/etc/maity-runner` and the
account's record. The account goes only if install's record names it;
without that account or its record, an existing `/var/lib/maity-runner`
or `/etc/maity-runner` stops `--purge` before any change.
`--purge` checks all of this before it touches anything. The account goes
first: if `userdel` fails (a process of the user's still runs), nothing
more is removed (the unit is already gone), and the next `--purge` goes
on from there. One that stopped
after the account was gone finishes, since the record still names it;
its directories are first checked against the uid in the record (owned
by it, no link, not writable by group or others). The hub keeps listing the runner until you
remove it in the dashboard. docs/runners.md, "Remove a runner", has the
steps in order, the packages included.

`maity-runner unit` prints the systemd unit shipped in the package
([`src/maity_runner/maity-runner.service`](https://github.com/oliver-zehentleitner/maity/blob/main/cli/runner/src/maity_runner/maity-runner.service)). It runs the
service as a dedicated user. It sets `RestartPreventExitStatus=78`, so a revoked
credential is not retried in a loop, and `KillMode=process`, so stopping
the service never ends the agents' tmux sessions.

## Upgrading from `maity runner`

A runner set up before 0.1.0 runs `maity runner serve`, which the new
`maity` no longer carries. Switch it over in this order, so the running
service is never left without its code:

1. Install the runner package beside `maity`, at the same version:
   `pipx install maity-runner` (the service:
   `sudo pipx install --global maity-runner`).
2. For the service, `sudo maity-runner install <your pairing URL>`. A
   unit install wrote (its `ExecStart` starts `maity runner serve`) is
   rewritten to start `maity-runner`, and install says `updated`;
   `/etc/maity-runner/runner.toml` is not touched (with `--force` neither), and an already paired
   runner needs no code. Without `--force`, a unit edited by hand is left
   alone and install stops: replace `maity runner serve` with
   `maity-runner serve` in its `ExecStart` yourself and keep your
   arguments. With `--force` such a unit is rewritten, and the
   configuration with it, as `--force` always did. Without systemd, start
   `maity-runner serve` where you started `maity runner serve`.
3. Restart the service (`sudo systemctl restart maity-runner`). The agents
   keep running; their sessions go on with what they started with.
4. Then upgrade `maity` (`pipx upgrade maity`, or `--global`).

Until then the old service keeps running; at its next start the new
`maity` says where the runner went and exits 78, which the unit does not
restart. An ssh host needs only `maity`, as before.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success |
| 1 | error (`check` found an error, a hub or file error) |
| 2 | usage, or refused before anything changed |
| 4 | refused: a placed agent's session, or Windows (use WSL) |
| 7 | the hub is in a maintenance window; `serve` never exits 7, it sleeps the window out |
| 78 | `serve`: a revoked credential, a configuration, state directory or answer the hub will not change, or a second service; the systemd unit does not restart it |
| 130 | interrupted (Ctrl-C) |
