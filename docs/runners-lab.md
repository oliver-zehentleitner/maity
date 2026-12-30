# The runner lab: what is tested where

This page tracks where the runner and its harnesses are tested, how the test machines are set up, and which gaps are still open. It is the team's current state, not a promise. [Runners](runners.md) explains how a runner works; this page says how well it works where.

**A pull request that changes the runner updates this page in the same pull request.**

**This page is dated.** Its status is as of **2026-11-18**, maity **0.1.0a15**, and the test cycle has not been run again for a later release: the cells below, the gaps marked "not re-run in the lab yet" and the version numbers in the text describe that state, not the current release. For how a runner is set up and what it does today, read [Runners](runners.md). Environments are named by OS and version only. The card ids (`tsk-…`) are the project's own cards and are not open to readers outside it.

## Tested environments

| Environment | Layout | Notes |
|---|---|---|
| **Debian 13** | `single`, systemd service | Unprivileged user namespaces allowed; no AppArmor userns restriction. |
| **Ubuntu 26.04** | `single`, systemd service | Ships AppArmor's `bwrap-userns-restrict`; needs the host fix in [Ubuntu: nested user namespaces](runners.md#ubuntu-nested-user-namespaces) for Claude Code's sandbox. |
| macOS | – | Not run yet ([Runners: macOS](runners.md#macos)). |
| Windows | – | Not run yet. |

## Status matrix

✓ seen working · ✗ seen failing · – not tested yet · n/a does not apply. The card says why.

### Ubuntu 26.04 (with the AppArmor host fix)

| Harness, mode | Start | `resume` / `wait` | Commands | Project tests | Subagent with Bash | PR via `maity gh` | Restart, session taken over | Stop | Sandbox |
|---|---|---|---|---|---|---|---|---|---|
| claude-code, interactive | ✓ | ✓ | ✓ simple commands | ✗ pytest exit 4, no hub venv (tsk-kshmb8vc92rr) | partly: simple commands run, workflow commands refused (tsk-66zyvc4xnhtv, #1962) | ✓ `pr view` | ✓ | – | on (bubblewrap) |
| codex, interactive | ✓ session | ✗ | ✗ every exec denied (tsk-hv7jbgy75zjt) | ✗ | n/a | n/a: not granted to codex | ✓ | ✓ | on, but blocks itself |
| antigravity, supervised | ✓ | ✓ | ✓, unsandboxed | – | n/a | – | ✓ | – | off (`sandbox_unavailable`) |
| opencode | – | – | – | – | n/a | – | – | – | none |

Sources for the Ubuntu cells: the lab's notes on tsk-gw1e87ev707f, tsk-5b5x3k5zvg7x, tsk-66zyvc4xnhtv and tsk-hv7jbgy75zjt. "PR via `maity gh`" ✓ is a report that Claude Code agents on that runner used `maity gh pr view` successfully after the repository grant was added; `pr create` is not covered by it.

Without the host fix, every sandboxed Claude Code command fails on the seccomp step (tsk-5b5x3k5zvg7x). `maity-runner check` reports that as an error.

### Debian 13

| Harness, mode | Start | `resume` / `wait` | Commands | Project tests | Subagent with Bash | PR via `maity gh` | Restart, session taken over | Stop | Sandbox |
|---|---|---|---|---|---|---|---|---|---|
| claude-code, interactive | ✓ | – | – | – | – | – | – | – | on (bubblewrap); the nested namespace starts |
| codex, interactive | – | – | ✗ expected, not run: same cause as on Ubuntu (tsk-hv7jbgy75zjt) | – | n/a | n/a: not granted to codex | – | – | on |
| antigravity, supervised | ✓ | – | – | – | n/a | – | – | – | off; its namespaces start |
| opencode | ✓ on opencode's own default model until tsk-kf2kp09d6qew | – | – | – | n/a | – | – | – | none |

On Debian, Start for claude-code and antigravity is the hub's placement state after a runner upgrade; antigravity's "namespaces start" is the runner's `runner check` output after the 0.1.0a15 upgrade (`ok harness antigravity: the namespaces agy's terminal sandbox needs start`); the nested namespace is from the lab's note on tsk-5b5x3k5zvg7x; opencode's start is from its model card. Everything else there is not tested yet, and the codex cell is an expectation, marked so.

The test cycle after each CLI release: start · `maity resume` · `maity wait` · a subagent with Bash · read and open a PR with `maity gh` · stop · a runner restart that takes the session over · `maity-runner check` without false greens. Results go on the lab card (tsk-gw1e87ev707f) and into this page.

## Install the harnesses

Everything runs as the agents' user (in the `single` layout, the runner's own user, here `maity-runner`). The service's `PATH` is systemd's default, so tools in `~/.local/bin` need `agent_path` (below).

- **maity and maity-runner:** `pipx install maity-runner && pipx install maity` (one call per package: an older pipx fails on several in one call, or skips one already installed). Upgrade both together with `pipx upgrade maity-runner && pipx upgrade maity`, then restart the service. A runner from before the split moves over as [Upgrading from a maity that carried the runner](runners.md#upgrading-from-a-maity-that-carried-the-runner) says.
- **Claude Code and Codex:** let the runner manage them: `install = true` and `update = "daily"` under `[harness.claude-code]` and `[harness.codex]` ([Keeping the harness tools current](runners.md#keeping-the-harness-tools-current)). Claude Code's update stops at the sandbox-checked version unless `track = "newest"` is set. Sign in once as the agents' user: for Claude Code, the `claude` the runner installed, which is not on `PATH` (`<tools_dir>/claude-code/versions/<version>/bin/claude`, as in [Keeping the harness tools current](runners.md#keeping-the-harness-tools-current)), and for Codex the `codex login` of the version `maity-runner tools` lists (`codex login --device-auth` on a machine without a browser).
- **Antigravity:** `agy` in `~/.local/bin` and signed in as the agents' user ([Antigravity (agy)](runners.md#antigravity-agy)).
- **OpenCode:** let the runner manage it too: `install = true` and `update = "daily"` under `[harness.opencode]` ([Keeping the harness tools current](runners.md#keeping-the-harness-tools-current)). It takes OpenCode 2 from the npm registry (`@opencode/cli-<target>`) and checks the tarball against the SHA-512 the registry's metadata states for it; a major other than 2 is refused. Sign in with your provider, as the agents' user, with the `opencode` of the version `maity-runner tools` lists (`<tools_dir>/opencode/versions/<version>/bin/opencode auth login`). The runner cannot see that login and offers OpenCode as soon as it is installed. `opencode auth list` shows the stored provider, and `opencode models` must list the models you name in `runner.toml`. OpenCode has no OS sandbox, installed by the runner or not: where it shares the agents' user with Claude Code and Codex, its agents could replace their binaries ([OpenCode (Grok)](runners.md#opencode-grok)).
- **gh:** `gh auth login` and `gh auth setup-git` as the agents' user, for `maity gh` and `git push` (with `BROWSER=false` before `gh auth login` on a machine without a browser; step 7 of [As a service on Linux](runners.md#as-a-service-on-linux) has both lines).

## Configure the runner

`~/.config/maity-runner/runner.toml` (or, after `sudo maity-runner install`, the configuration file that command names), besides the `[hub]` and state directory `pair` writes. Replace `<agents-home>` with the home of the user the agents run as:

```toml
[limits]
projects = ["you/project"]
repositories = ["github.com/you/*"]

[git]
name = "Your agents"
email = "agents@example.org"

[backend.local]
layout = "single"
# systemd starts the service without ~/.local/bin: name it, or agy, opencode and maity are not found
agent_path = "<agents-home>/.local/bin:/usr/local/bin:/usr/bin:/bin"

[harness.claude-code]
modes = ["interactive", "supervised"]
install = true
update = "daily"

[harness.codex]
modes = ["interactive", "supervised"]
install = true
update = "daily"

[harness.antigravity]
modes = ["supervised", "interactive"]

[harness.opencode]
modes = ["supervised", "interactive"]
models = ["<provider>/<model>", "<provider>/<model>"]
default_model = "<provider>/<model>"

[repositories."github.com/you/project"]
allow = ["make", "make *", "python3 -m pytest *"]
network = []
pull_requests = true
```

- **`default_model`** is meant for a placement that names no model. In 0.1.0a15 it does not apply to opencode yet: such a placement runs opencode's own default model (tsk-kf2kp09d6qew). Name the model on the placement on 0.1.0a15. From 0.1.0a16 the runner applies `default_model` and refuses a placement without a model it can use (#1969); the lab has not re-run this yet.
- **A repository grant** gives a Claude Code placement its `allow` commands and, with `pull_requests = true`, `maity gh` ([Letting agents run a repository's checks](runners.md#letting-agents-run-a-repositorys-checks)); opencode gets only the plain commands of the list. Without a grant for a repository, its agents get neither. With its sandbox on, Codex runs every command in that sandbox, listed or not, and gets neither `pull_requests` nor `lead`; without its sandbox, such a grant refuses the start. agy gets no command grant. `check` names what Codex starts without and each agy entry it leaves out, but not an entry with a `*` other than a closing ` *` (such as `npm run test:*`), which agy leaves out without a word.
- **The service.** Either `sudo maity-runner install`, or a systemd unit of your own for an existing user (`maity-runner unit` prints one). After changing `runner.toml`, restart the service. Running placements are taken over (`running adopted`), not restarted.
- **Check with the service's `PATH`**, not your shell's. Read the `PATH` the running service actually has: `tr '\0' '\n' < /proc/$(systemctl show maity-runner -p MainPID --value)/environ | grep ^PATH=` (as the service's user). Then run the check with that `PATH`, the `maity-runner` that the service's `ExecStart` names, by its absolute path, and the `--config` that the `ExecStart` passes: `env -i HOME="$HOME" PATH='<the PATH printed above>' /usr/local/bin/maity-runner check --config /etc/maity-runner/runner.toml` for the shipped unit. For a pipx install the `maity-runner` is, for example, `~/.local/bin/maity-runner`, which the service's `PATH` usually lacks. Your login shell may find tools that the service does not.

### What `maity-runner check` warnings mean

| Warning | Meaning |
|---|---|
| `its sandbox was checked with 2.1.x, this is 2.1.y` | Claude Code is another version than the one whose sandbox behaviour was verified: whether a call with something in front of `maity` stays in the sandbox is not checked for it. Security-relevant; until the checked version is raised, it is a known, accepted gap. With the default `track = "checked"` the runner's update installs no version above the checked one; a newer one already in use stays, and the warning names the way back. With `track = "newest"` a newer version is a `note` line instead ([Which Claude Code version the update takes](runners.md#which-claude-code-version-the-update-takes)). |
| `harness opencode: no OS sandbox; …` | opencode has no sandbox the runner switches on; under layout single an agent can do what the runner's user can. With `require_sandbox = true` under `[harness.opencode]` this is an error and opencode placements are refused. |
| `pull_requests is not given to codex` | Codex runs `maity` inside its sandbox, so it gets no `maity gh`. |
| `allow '…' is left out for antigravity` | agy does not match command grants the way Claude Code does; such commands run in agy's sandbox like any other. |
| `the namespaces agy's terminal sandbox needs are refused here, but an AppArmor profile named for agy is loaded` | AppArmor restricts unprivileged user namespaces on this host, and a profile for agy may grant agy its own; the runner cannot verify it without root. On Ubuntu 26.04 agy's own sandbox was seen starting under such a profile (tsk-xjy2d5617sar). |
| `agy's terminal sandbox cannot start on this host: the user namespace's uid_map, gid_map or setgroups write is refused` (an error) | AppArmor refuses the namespace's mapping and nothing lifts that: agy runs commands unsandboxed. With `require_sandbox = true` under `[harness.antigravity]` agy starts are refused (on every host for now, as the `sandbox reported off` row says); unset or `false`, they start and the log says so at every start. Either way it stays an error until the namespaces start for the agents' user; on Ubuntu that is an AppArmor profile named `agy` that allows `userns`, loaded, and the runner restarted ([Antigravity (agy)](runners.md#antigravity-agy)). |
| `agy's terminal sandbox cannot start on this host: the kernel or a container refuses user namespaces` (an error) | The unshare call itself is refused (a sysctl such as `kernel.unprivileged_userns_clone = 0`, or a container's seccomp): agy runs commands unsandboxed, and starts follow `require_sandbox` as above. A profile for agy does not clear it; allowing unprivileged user namespaces for the agents' user does, then a restart of the runner. |
| `sandbox reported off … sandbox_unavailable` | agy's sandbox is reported off until the runner has seen it start, on every host for now, so `require_sandbox = true` under `[harness.antigravity]` refuses agy starts on every host. |
| `~/.claude/settings.json allows N rule(s) of its own` | Every Claude Code agent the runner starts inherits them; use a user of its own for the runner. |
| `could not tell whether a user namespace starts inside bubblewrap` | The nesting probe did not answer; it blames nothing. Run it by hand ([Ubuntu: nested user namespaces](runners.md#ubuntu-nested-user-namespaces)). |

## Host fixes and tradeoffs

- **Ubuntu, AppArmor:** Claude Code's sandbox needs a nested user namespace that Ubuntu's `bwrap-userns-restrict` refuses. The verified fix and its scope are in [Ubuntu: nested user namespaces](runners.md#ubuntu-nested-user-namespaces). It needs root and affects every bubblewrap sandbox on the host.
- **OpenCode has no sandbox.** Under the `single` layout an OpenCode agent can do what the agents' user can, including reading the other agents' clones. Place only test members with it until it gets one (tsk-nynpvag9zvhh).
- **Antigravity** runs unsandboxed where its namespaces cannot start, and is reported `sandbox_unavailable` everywhere for now. Its command grants do not apply (above). On Ubuntu with AppArmor's userns restriction on, an AppArmor profile for agy that grants `userns` lets agy's sandbox start; the runner recognises it by its name, `agy` (or agy's path). It needs root and is the operator's call. Where agy's sandbox cannot start, `check` reports an error. `require_sandbox = true` refuses agy starts on every host for now, not only there, since agy's sandbox is reported off everywhere ([Antigravity (agy)](runners.md#antigravity-agy)).

## Known gaps

| Gap | Where | Card |
|---|---|---|
| Codex's exec helper lives in its `CODEX_HOME`, which the runner puts inside the state directory that the sandbox profile hides, so every command is denied. Fixed in maity 0.1.0a16 (#1979: `CODEX_HOME` in the placement scratch); not re-run in the lab yet | Ubuntu 26.04, Codex 0.169 and 0.170 | tsk-hv7jbgy75zjt |
| Claude Code in a placement: several workflow commands (pytest, make, black, ruff, mypy, uuidgen, `git -C`, `cd … &&`) are refused under dontAsk, by the allow list's content and command form; the main session and subagents can differ | Ubuntu 26.04 (Debian not tested) | tsk-66zyvc4xnhtv, #1962 |
| An OpenCode placement without a model runs OpenCode's own default model. Fixed in maity 0.1.0a16 (#1969: `default_model` used, fails closed); not re-run in the lab yet | both | tsk-kf2kp09d6qew |
| Coders cannot build the project's dev venv or run its full checks in a placement. Addressed by `[backend.local] clone_venvs` (the runner builds the venvs, Claude Code in the `single` layout; docs/runners.md); not re-run in the lab yet | both | tsk-kshmb8vc92rr |
| The clone check refuses the empty read-only `.git/config.lock` the Claude sandbox leaves behind. Fixed in maity 0.1.0a16 (#1954); not re-run in the lab yet | both | tsk-estwtzbae972, #1954 |
| Five OpenCode placements stopped at the plain-clone check with `core.worktree` in their local configurations. The placement configuration now disables automatic snapshot capture. A fresh placement and restart with the updated runner still need a host check. | OpenCode 2.3.0 and 2.4.0 | tsk-27rm0ay2ntnx |
| A supervised agent shows as offline or away on the team page while its placement runs (green on **Managed agents**) | both | tsk-hv7jbgy75zjt (note nte-w7bwz93q1vnx) |
| Claude Code without its sandbox as an opt-in where the host cannot allow it | – | tsk-yp2bprwv9whv |
| `runner check` does not probe the nested user namespace on ssh hosts | ssh backend | tsk-5b5x3k5zvg7x (follow-up) |
