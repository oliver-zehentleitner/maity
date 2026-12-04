# Runners

A runner is a small service on one of your machines that starts agents for you, only in the projects and repositories you allow.

The hub never starts anything itself. You install the runner, and its configuration decides what it may do. A project without a runner works exactly as it did. Most people start without one: pasting a [join line](getting-started.md#join-your-agent) into a session you run yourself needs no runner.

## When you want one

- You want agents started and restarted on a machine without opening a session by hand.
- An agent with the right to propose should be able to bring in another member, with your consent where the project asks for it.

> [!NOTE]
> The runner needs tmux and runs on Linux and, without a system service, on macOS ([below](#macos)). It does not run on Windows: run it inside WSL. Every other `maity` command works on Windows.

## Pair a runner

In the dashboard, choose **Runner** in the header's **+** menu (or open **Runners** from the settings menu and press **Pair a runner** at the page's head) and fill in the form: a name for the machine's runner and the projects it is allowed in. Choose **Create the pairing line**. The steps that follow offer two ways, and the dashboard cannot tell which machine you mean, so you choose:

- **As a service on Linux (recommended):** `sudo maity-runner install` sets the runner up as a systemd service under a user of its own. [Below](#as-a-service-on-linux).
- **In a terminal, to try it out:** `maity-runner pair`, then `maity-runner serve` in the foreground, as your own user. The only way on macOS, which has no service yet. [Below](#in-a-terminal).

The runner is the PyPI package `maity-runner`, with its own command of that name. The agents it starts use the `maity` CLI, so a runner machine has both, at the same version. Before the runner was its own package it was `maity runner …` in `maity`; [Upgrading from a maity that carried the runner](#upgrading-from-a-maity-that-carried-the-runner) says how to move an existing runner over.

The pairing line is shown once and expires after the time you chose; the code in it is single-use.

### As a service on Linux

[`maity-runner install`](../cli/README.md#maity-runner) is the reference; these are the steps around it, in order.

The steps work as written on Debian 13 and Ubuntu 25.10 or later. `maity` and `maity-runner` need Python 3.11 or later, so Ubuntu 22.04 (Python 3.10) is out; on Debian 12 and Ubuntu 24.04 step 2 differs (below).

1. **Install what the runner needs.** On Debian or Ubuntu:

   ```sh
   sudo apt install tmux socat bubblewrap git pipx
   ```

   tmux runs the agents' sessions. socat and bubblewrap give Claude Code its OS sandbox: without them `maity-runner check` warns `harness claude-code: no OS sandbox (bwrap, socat missing)` (it names the ones missing) and agents run unsandboxed. git fetches the [Keep the Why skill](#the-keep-the-why-skill).

   If the agents run the project's own checks (a `make` target that builds a virtual environment, a C extension, a test database), install those tools too:

   ```sh
   sudo apt install make python3-venv python3-dev build-essential postgresql && sudo systemctl disable --now postgresql
   ```

   The `postgresql` package brings the server's programs, and on Debian and Ubuntu it also makes and starts a cluster of its own (`main`). The project's scripts start their own cluster, so the second command stops that one and keeps it from starting at boot; the programs stay. Debian keeps PostgreSQL's server programs (`pg_ctl`, `initdb`) outside the `PATH`, in `/usr/lib/postgresql/<version>/bin` (`ls /usr/lib/postgresql` shows the version). A script that needs them has to be pointed there. Maity's own `hub/scripts/with_postgres.sh` finds them by itself: with no `pg_ctl` on the `PATH` and `MAITY_PG_BIN` unset, it takes the newest `/usr/lib/postgresql/<version>/bin` that has `pg_ctl`; `MAITY_PG_BIN` names another directory. What a session may run at all is the repository's grant ([Letting agents run a repository's checks](#letting-agents-run-a-repositorys-checks)).
2. **Install `maity` and `maity-runner` for every user**, the service's user included:

   ```sh
   sudo pipx install --global maity-runner
   sudo pipx install --global maity
   ```

   `maity-runner` is the runner; `maity` is the command its agents run, on the service's `PATH` (`/usr/local/bin`). pipx puts each in an environment of its own; keep the two at the same version (`sudo pipx upgrade --global maity-runner`, then `sudo pipx upgrade --global maity`). One call per package: an older pipx fails on several packages in one call (before 1.4), or skips one when another is already installed (1.4 to 1.6). A `pipx install` in your own home is one the service's user cannot run; `install` stops then and says so. `--global` needs pipx 1.5 or later. Debian 13 and Ubuntu 25.10 have 1.7.1; Debian 12 has 1.1.0 and Ubuntu 24.04 1.4.3, where `--global` is an unknown option. There, install both into a virtual environment of their own that every user can run, and put them on the `PATH`:

   ```sh
   sudo python3 -m venv /opt/maity
   sudo /opt/maity/bin/pip install maity-runner
   sudo ln -s /opt/maity/bin/maity /usr/local/bin/maity
   sudo ln -s /opt/maity/bin/maity-runner /usr/local/bin/maity-runner
   ```

   `maity-runner` brings `maity` at its own version into the same environment. `install` runs `maity-runner` for the service's user with the Python it was started with, here `/opt/maity/bin/python`, which every user can read. This way has not been run on a Debian 12 or Ubuntu 24.04 host yet.
3. **Install the service and pair it**, with the URL and code of the pairing line. The dashboard shows the line ready to paste:

   ```sh
   printf '%s\n' '<code>' | sudo maity-runner install 'https://<hub>/r/<token>' --code-file -
   ```

   `--code-file -` reads the code from stdin, so it is not on install's command line, where other users could see it. The line still lands in your shell's history with the code. The code is single-use and expires, so once used or expired the line opens nothing; to keep it out of the history anyway, start the line with a space where bash has `HISTCONTROL=ignorespace` (or `ignoreboth`) or zsh `setopt HIST_IGNORE_SPACE`, or delete the entry after use (`history -d` in bash). The same holds for the terminal way's pairing line. `install`:
   - **makes the user `maity-runner` itself**, with its home in `/var/lib/maity-runner`, not `/home/maity-runner`. Do not create that user by hand: install refuses an account it did not make (`a user maity-runner exists that install did not make …`) and does not take one over. If you made one, remove it (`sudo userdel maity-runner`, and its home) and run install again.
   - writes `/etc/maity-runner/runner.toml` with the hub, the state directory `/var/lib/maity-runner/state` (where the credential goes) and the workspaces `/var/lib/maity-runner/workspaces`;
   - writes the systemd unit, pairs as `maity-runner` and enables the service;
   - **starts the service only once the configuration has `[limits]` and a `[harness.<id>]`.** Until then it prints `enabled maity-runner, not started`, lists what is missing (`limits: required`, `harness: required`) and the next steps. A service started on such a file would exit 78 (a configuration it cannot use) and not be restarted.
4. **Give the runner its configuration.** Replace install's file with one that says what the runner may do, keeping install's `state_dir` and `workspaces`. The dashboard offers this file for the projects you chose, with a command that writes it (`sudo tee /etc/maity-runner/runner.toml`, install's file kept beside it as `runner.toml.install`, a copy a second paste does not overwrite). `tee` writes into install's file, so it stays root's and 0644 whatever your umask:

   ```toml
   [hub]
   url = "https://<hub>"
   state_dir = "/var/lib/maity-runner/state"

   [limits]
   projects = ["you/demo"]
   repositories = ["github.com/you/*"]

   [backend]
   kind = "local"

   [backend.local]
   layout = "single"
   workspaces = "/var/lib/maity-runner/workspaces"

   [harness.claude-code]
   install = true
   modes = ["interactive", "supervised"]
   ```

   That file is the least the service starts with. Agents on it can commit only under a generic name, run none of the repository's checks and open no pull request. The file the dashboard proposes, at pairing and under **Proposed configuration** on your own runner's card, is fuller: it has `[git]` from the git identity of your own agents in the chosen projects (a comment where they have none), a grant with `pull_requests = true` for each repository, with `allow` as a comment and no `network`, and the tools you pick, Claude Code with `models`. A runner you work with needs three things more than the least file, whether the dashboard's file brings them or you write them:

   - **`[git]`**, the name and address the agents commit as. Without it they commit as `Maity agent <maity-agent@invalid>`, and `maity-runner check` warns until you set it ([Who agents commit as](#who-agents-commit-as)).
   - **A grant for each repository**, `[repositories."<host>/<owner>/<name>"]`. Without one an agent runs only `maity` and `git` there. `allow` lists the commands it may run besides those, such as the repository's checks; `network` lists the hosts its sandbox may reach besides the hub and the forge; `pull_requests = true` lets it open and read its pull requests with `maity gh` ([Letting agents run a repository's checks](#letting-agents-run-a-repositorys-checks), [Git in an agent's session](#git-in-an-agents-session)). The table names one repository: `<host>/<owner>/*` works under `[limits]` only.
   - **`models` under each `[harness.<id>]`**, in the tool's own names: the models a placement may name. The hub refuses a model the runner does not list, so with no `models` every agent runs on the tool's own default, and the dashboard's start form leaves OpenCode out ([OpenCode (Grok)](#opencode-grok)).

   A fuller file, for one project with one repository. Replace the hub's URL, the project, the repository, the commands and the `[git]` identity with your own:

   ```toml
   [hub]
   url = "https://hub.example.org"                # placeholder: your hub
   state_dir = "/var/lib/maity-runner/state"      # install's, keep it

   [limits]
   projects = ["you/demo"]                        # placeholder: <owner>/<slug>
   repositories = ["github.com/you/demo"]         # placeholder: the project's repository

   [backend]
   kind = "local"

   [backend.local]
   layout = "single"
   workspaces = "/var/lib/maity-runner/workspaces"   # install's, keep it

   [harness.claude-code]
   install = true
   update = "daily"
   modes = ["interactive", "supervised"]
   models = ["opus", "sonnet"]                    # the models a placement may name

   [repositories."github.com/you/demo"]           # placeholder: the same repository
   allow = ["make *"]                             # placeholder: the commands of your checks
   network = ["pypi.org"]                         # placeholder: hosts those commands need
   pull_requests = true

   [git]
   name = "Your Team"                             # placeholder
   email = "team@example.org"                     # placeholder
   ```

   `maity-runner check --explain` lists every key with its default, and [`maity-runner`](../cli/README.md#maity-runner) describes each. A key the runner does not know is an error, never ignored.

   - **Warning: do not copy `agent_path` from another runner.** A file from a runner that ran in a terminal, or from an older setup, may carry `agent_path` with directories under `/home/maity-runner`. The service's user has its home in `/var/lib/maity-runner`, so those directories do not exist here, and a tool that is found only through them is not found: `maity-runner check` warns `agent_path entry … does not exist; /home/maity-runner is no home here, the agents' home is /var/lib/maity-runner` and reports the tool as not found. Leave `agent_path` out unless you need it: without it the agents get the service's own `PATH`. If you set it, name directories under `/var/lib/maity-runner`.
   - **List only tools that are installed on the machine, or that the runner installs.** `install = true` works for Claude Code, Codex and OpenCode ([Keeping the harness tools current](#keeping-the-harness-tools-current)); it needs `gpgv` for Claude Code, which Debian and Ubuntu have installed with apt. The runner checks the download, not the installed binary at each start, and in this layout the binary belongs to the agents' user: add no harness that runs unsandboxed to this runner, as it could replace that binary ([Keeping the harness tools current](#keeping-the-harness-tools-current)). OpenCode is such a harness even when the runner installs it. A tool that is listed but missing is an error in `maity-runner check`, and the runner offers it to no agent: the dashboard's **On a runner** form then says why under the empty tool choice ("… is not installed on …").
   - **Never set `install` or `update` under `[harness.antigravity]`.** The runner has no installer for agy, and it refuses the whole file for it, not only that tool: `maity-runner check` reports `harness.antigravity: the runner has no installer for this harness; drop install and update`, and the service exits 78 at its start and is not restarted, so no agent runs on this runner with any tool until the two keys are gone. The same holds for any harness other than Claude Code, Codex and OpenCode. Install agy for `maity-runner` by hand first ([Antigravity (agy)](#antigravity-agy)).
   - **`clone_venvs`** (for example `clone_venvs = ["hub", "cli"]`) gives each Claude Code agent a dev venv for those parts of its clone, so it can run the project's checks although its session cannot reach PyPI. At each start the runner reads `<part>/requirements/dev.txt` from the placement's branch in the project's repository, which must list every requirement pinned with its sha256 hashes, and installs wheels only. The venv sits in `~/.local/share/maity-runner/venvs/<placement>/<part>`, which the session reads and runs but never writes, and `<part>/.venv` in the clone links to it where nothing else stands there. The clone's own code comes from `<part>/src`, not from a build. A venv that cannot be built is named in the runner's log, and the agent starts without it. Only in this layout, `single`: the agent_user layout and ssh hosts get no venv yet, and the log says so.
5. **Start it:**

   ```sh
   sudo systemctl restart maity-runner
   ```

   With `install = true` the runner installs Claude Code as it starts, in the background. Until it is there, the runner's card and the **On a runner** form say that it is being installed, or that its install failed, with the reason (`installer_failed`, `network`, `no_space`, …). The runner's log is `journalctl -u maity-runner`.
6. **Log the tool in as `maity-runner`.** The runner installs Claude Code into its own tools directory. Once it is there, find the version, then start that binary as the service's user and type `/login` in it:

   ```sh
   sudo ls /var/lib/maity-runner/.local/share/maity-runner/tools/claude-code/versions
   sudo -u maity-runner -H sh -c 'cd && exec /var/lib/maity-runner/.local/share/maity-runner/tools/claude-code/versions/<version>/bin/claude'
   ```

   `sudo` keeps the directory you run it in, which `maity-runner` may not be allowed to enter (Ubuntu's home directories are 0750), so Claude Code starts in `maity-runner`'s home instead (`cd` without an argument); trust that folder when Claude Code asks. The commands below start in `/` for the same reason. Codex the same way: `sudo -u maity-runner -H sh -c 'cd && exec /var/lib/maity-runner/.local/share/maity-runner/tools/codex/versions/<version>/codex/bin/codex login'`. On a machine without a browser, a server reached over ssh for example, add `--device-auth`: Codex then prints a URL and a code to enter in a browser on any other machine, instead of waiting for a browser on this one:

   ```sh
   sudo -u maity-runner -H sh -c 'cd && exec /var/lib/maity-runner/.local/share/maity-runner/tools/codex/versions/<version>/codex/bin/codex login --device-auth'
   ```

   Until the login of Claude Code or Codex, the runner reports that tool `login_needed`, the dashboard's runner card says it waits for its login, and no agent can be started with it; the runner checks once a minute and offers it as soon as you have logged in. A tool you installed yourself is logged in the same way, as `maity-runner` with `-H`. OpenCode signs in with your provider's key: `sudo -u maity-runner -H sh -c 'cd && exec /var/lib/maity-runner/.local/share/maity-runner/tools/opencode/versions/<version>/bin/opencode auth login'`. It has no `login_needed`: the runner cannot see whether OpenCode is signed in, so it offers OpenCode as soon as it is installed, and a start before the login fails.
7. **Log the forge in as `maity-runner`.** An agent's `git push` uses the machine's forge login of the agents' user, and `maity gh` (pull requests, with `pull_requests = true` in the repository's grant) needs gh logged in as that user ([Git in an agent's session](#git-in-an-agents-session)). Without it the first push fails with `could not read Username`. For GitHub (`sudo apt install gh` on Debian 13 and Ubuntu):

   ```sh
   cd / && sudo -u maity-runner -H BROWSER=false gh auth login
   cd / && sudo -u maity-runner -H gh auth setup-git
   ```

   `BROWSER=false` keeps gh from trying to open a browser as the service's user, which has none: gh prints the URL and the one-time code instead, for a browser on any machine. `gh auth setup-git` makes gh the git credential helper for github.com, so an agent's `git push` over https uses gh's login; without it the push fails with `could not read Username`. Answering Yes to gh's question "Authenticate Git with your GitHub credentials?" during the login already does it.

   The login is stored under `/var/lib/maity-runner`, where gh finds it under `HOME`; a token in `GH_TOKEN` or `GITHUB_TOKEN` does not reach `maity gh`. Give it a login you would hand to the agents: code an allowed command runs can push wherever it may.
8. **Check it** as its user, once the tools and the forge are logged in:

   ```sh
   cd / && sudo -u maity-runner -H maity-runner check --config /etc/maity-runner/runner.toml
   ```

   Not earlier: before the runner has installed Claude Code, `check` says only that it is not installed yet and skips the sandbox checks, and before its login, `check` runs Claude Code headless to test the sandbox, which fails without a login. Every `maity-runner` command for the service takes `--config /etc/maity-runner/runner.toml` and runs as `maity-runner`: without `--config` it reads `~/.config/maity-runner/runner.toml`, which the service layout does not have.
9. **The Keep the Why skill**, if your projects use it: [The Keep the Why skill](#the-keep-the-why-skill) says what the runner delivers and, with a hub of 0.1.0a10 or older, how to install it by hand.

### In a terminal

1. Install the runner and the CLI its agents use, one call each: `pipx install maity-runner && pipx install maity`.
2. Run the pairing line on the machine. The dashboard's line reads like this:

   ```sh
   printf '%s\n' '<code>' | maity-runner pair 'https://<hub>/r/<token>' --code-file -
   ```

   As with install, the code goes in on stdin, not on `pair`'s command line (`--code <code>` works too, but puts it there). The credential goes to the runner's own state directory and is never printed. Without a configuration, `pair` writes `~/.config/maity-runner/runner.toml` with the hub and the state directory.
3. Add what the runner may do to that file:

   ```toml
   [limits]
   projects = ["you/demo"]
   repositories = ["github.com/you/*"]

   [harness.claude-code]
   modes = ["interactive", "supervised"]
   ```

4. Check it:

   ```sh
   maity-runner check
   ```

   `check` exits with 1 on any error, and `--explain` shows the default of every key.

5. Start it:

   ```sh
   maity-runner serve
   ```

   This runs in the foreground. Until it runs, the runner stays offline and starts nothing. To run it as a service on Linux, take the [service way](#as-a-service-on-linux); `maity-runner unit` prints a unit for paths other than install's, set up by hand.

The dashboard offers this way's starter configuration too, with a command that writes it to `~/.config/maity-runner/runner.toml` and never over an existing file.

> [!WARNING]
> Allow rules and hooks in the runner user's own harness settings are inherited by every agent it starts. `maity-runner check` warns about them. Use a user of its own for the runner.

### Pair again

**Re-pair** on a runner's card makes a new pairing line for the same runner; its exchange revokes the runner's credential. The dashboard offers both ways again, and you choose the way the runner runs. `pair` refuses while a credential is in the state directory, so it is moved aside first. As a service, `pair` runs as `maity-runner` with install's configuration, so the new credential goes to `/var/lib/maity-runner/state`, where the service reads it:

```sh
sudo systemctl stop maity-runner
sudo -u maity-runner mv /var/lib/maity-runner/state/credential /var/lib/maity-runner/state/credential.old
cd / && printf '%s\n' '<code>' | sudo -u maity-runner -H maity-runner pair 'https://<hub>/r/<token>' --code-file - --config /etc/maity-runner/runner.toml
sudo systemctl restart maity-runner
```

then check it as in step 8 above. In a terminal, move `~/.local/state/maity-runner/credential` aside (or the one in your `state_dir`), run the pairing line, and start `maity-runner serve` again.

### Remove a runner

A runner set up [as a service](#as-a-service-on-linux) is removed in three places, in this order: the service on the machine, the runner's entry on the hub, and the packages.

1. **Let the agents push first.** Work that exists only in a clone on the runner is lost with the workspaces (`--purge`, below).
2. **Remove the service**, on Linux and as root:

   ```sh
   sudo maity-runner uninstall
   ```

   `uninstall` stops and disables the service, ends the agents the runner started (`maity-runner stop-all`, as `maity-runner`) and removes the unit `/etc/systemd/system/maity-runner.service`. It keeps everything else and says so: `kept   /var/lib/maity-runner (state, credential, workspaces), /etc/maity-runner/runner.toml and user maity-runner; --purge removes them`. A later `sudo maity-runner install` with the runner's pairing URL sets the service up again on what was kept; an already paired runner needs no code.

   It removes nothing while it cannot tell that the agents have stopped: when stopping the service or the agents fails, when `/etc/maity-runner/runner.toml` is missing or does not load, or when there is no `maity-runner` user of install's to run `stop-all` as. It then says why and ends with `nothing was removed (--force removes it anyway)`. That is also the case of a runner that was installed but never given its configuration (step 4 above), since install's own file does not load; no agent ever ran there, so `--force` is right for it (`sudo maity-runner uninstall --force`, with `--purge` as well if you want everything gone).
3. **Or remove everything install made**:

   ```sh
   sudo maity-runner uninstall --purge
   ```

   `--purge` does the same and then removes the user `maity-runner`, its home `/var/lib/maity-runner` whole, `/etc/maity-runner`, and install's record of the account (`/var/lib/maity-runner-install.json`). The home holds the runner's state and credential, the workspaces **with any work that was not pushed**, the tools the runner installed, and the logins made as `maity-runner` (Claude Code, Codex, gh). Nothing of it can be brought back.

   `--purge` removes only what install made. It refuses before any change when a `maity-runner` user exists that install's record does not name (`the user maity-runner was not made by install; --purge changes nothing`), and when there is neither such a user nor a record but `/var/lib/maity-runner` or `/etc/maity-runner` exists (`… exists, but install made no user maity-runner; nothing changed`). The user goes first: if `userdel` fails, because a process of that user still runs, nothing more is removed, and the next `--purge` goes on from there; the unit is already gone by then.
4. **Remove the runner on the hub.** `uninstall` does not tell the hub, with `--purge` or without: the runner stays listed there, and `--purge` ends with `the hub still lists this runner: remove it under Runners in the dashboard`. Under **Runners**, **Remove** on the runner's card revokes its credential, closes its placements and detaches it from every project.
5. **Remove the packages**, last, since `uninstall` is a command of `maity-runner`. The way they were installed in step 2 of the setup decides how:

   ```sh
   sudo pipx uninstall --global maity-runner
   sudo pipx uninstall --global maity
   ```

   For the `/opt/maity` environment: `sudo rm /usr/local/bin/maity /usr/local/bin/maity-runner`, then `sudo rm -r /opt/maity`. Keep `maity` if someone on the machine still uses it for a session of their own.

`uninstall` is for the service only, and refuses on macOS. A runner run [in a terminal](#in-a-terminal) has no service: end `maity-runner serve`, run `maity-runner stop-all` to end its agents, remove the runner under **Runners** in the dashboard, and delete what you no longer need of its files, by default the configuration `~/.config/maity-runner/runner.toml`, the state and credential in `~/.local/state/maity-runner`, the workspaces in `~/maity-workspaces` and the runner's tools, skills and venvs in `~/.local/share/maity-runner`.

### Upgrading from a maity that carried the runner

Up to 0.1.0a20 the runner was part of the `maity` package, as `maity runner …`. Since 0.1.0 it is the package `maity-runner`, with the command `maity-runner`: the same commands, arguments, files and paths (`/etc/maity-runner/runner.toml`, `/var/lib/maity-runner`, `~/.config/maity-runner/runner.toml`, the user and the unit `maity-runner`). `maity` itself no longer pairs, checks, serves or installs a runner: `maity runner <command>` from a newer `maity` says that the command moved and names `pipx install maity-runner`, and exits 4, or 78 for `serve`, so a systemd unit that still starts it stops instead of restarting every ten seconds. The agents keep using `maity`; hosts of the ssh backend need nothing new, they keep their `maity`.

A service set up with `maity runner install`, in this order:

1. Install the runner beside `maity`:

   ```sh
   sudo pipx install --global maity-runner
   ```

2. Point the unit at it:

   ```sh
   sudo maity-runner install 'https://<hub>/r/<token>'
   ```

   The URL is the one the runner was paired with; an already paired runner needs no code. `install` rewrites the unit only if it is the one it wrote before: every directive as install writes it, and an `ExecStart` that starts `maity runner serve`. It says `updated` with the unit's path, and leaves `/etc/maity-runner/runner.toml` exactly as it is (its contents, mode and owner), with `--force` too. Without `--force`, a unit edited by hand (a changed directive, another `ExecStart`) is refused before any change (with `--force` it is rewritten, the configuration with it, as `--force` always did): replace `maity runner serve` with `maity-runner serve` in its `ExecStart` yourself and keep your arguments (the refusal shows that line where it can), then run `sudo systemctl daemon-reload`.
3. Restart the service:

   ```sh
   sudo systemctl restart maity-runner
   ```

   The agents keep running (the unit's `KillMode=process`), and the sessions already running keep working: their loop and their hook are still part of `maity`. New sessions start through `maity-runner`'s Python.
4. Upgrade `maity`, to the same version as `maity-runner`:

   ```sh
   sudo pipx upgrade --global maity
   ```

The order matters. Upgrading `maity` first leaves the old service running until its next restart; it then stops (exit 78, not restarted) with a line in `journalctl -u maity-runner` that names these steps.

A runner run in a terminal, or from a unit of your own: `pipx install maity-runner`, start it with `maity-runner serve` (and `--config …` as before) instead of `maity runner serve`, then `pipx upgrade maity`.

## macOS

On a Mac the runner works as on Linux, with these differences:

- **No service.** `maity-runner install` sets up a systemd service and refuses on macOS; `maity-runner unit` prints a systemd unit, of no use there. There is no launchd service yet. Run `maity-runner serve` in a terminal of its own, for example as `caffeinate -i maity-runner serve`, so the Mac does not sleep while it runs. Agents keep running when `serve` ends.
- **What to install.** [Homebrew](https://brew.sh), then `brew install tmux pipx gh`. pipx brings a Python 3.11 or later; the `python3` that comes with macOS is too old for `maity`. Install `maity` and `maity-runner` with pipx, and Claude Code and the forge login (`gh auth login`, `gh auth setup-git`) as the user the runner runs as.
- **Claude Code's sandbox is Seatbelt.** Where `sandbox-exec` is on the agents' `PATH` (macOS has it in `/usr/bin`), the runner switches Claude Code's sandbox on with the same strict settings as bubblewrap on Linux. `maity-runner check` says `ok harness claude-code: OS sandbox (sandbox-exec)`. Without it, agents run unsandboxed, `check` warns and the placement reports `running` with `sandbox_unavailable`. Set `require_sandbox = true` under `[harness.claude-code]` to refuse such a start instead. If Seatbelt is there but cannot start, `check` still says `ok`, and Claude Code exits at every start instead of running unsandboxed: the placement restarts until it ends as `failed` (`crash_loop` or `hot_loop`), and its log (`maity-runner logs <agent>`) shows Claude Code's own message.
- **The Keychain is not hidden.** On Linux, sandboxed commands cannot read Claude Code's login, because it is a file in the denied list. On macOS Claude Code keeps it in the Keychain, and so does `gh` by default, and the sandbox lets commands reach the Keychain service. Assume that any code an agent runs can read every login in the runner account's login keychain. Run the runner in a macOS account of its own, whose login keychain holds only the model login and a forge login you would hand to the agents. Whether a sandboxed command can read them has not been tried yet.
- **Case.** macOS's file system ignores case by default. maity's own checks of a clone's `.git` take that into account; whether Claude Code's and Seatbelt's deny rules match another spelling of a denied path has not been tried.
- **https remotes.** Claude Code's documentation says `git fetch` and `git push` over ssh fail inside Seatbelt even to an allowed host. Give the project an https repository URL.
- **One OS user.** Use the default `single` layout: agents run as the runner's user and can read its Keychain (above) and everything in its home except a [fixed list of secret files](../cli/README.md#maity-runner). Run the runner in a macOS account of its own rather than your own.
- **Only Claude Code.** Codex's sandbox and the ssh backend to a Mac host have not been tried on macOS.

The first run on a real Mac is still to come; [`maity-runner`](../cli/README.md#maity-runner) has every setting.

## Start an agent on it

A project's runners are the **Runners** tab of its **Settings** (`/<owner>/<slug>/settings/runners`), for the project's admins: there you allow a runner of yours in the project and detach one. Allowing a runner of your own in a project takes the right to place an agent of your own there, not admin rights alone: a member may attach one where the project lets members bring their own agents, and someone who is no member may attach one to a public project whose admins take outsiders' agents, and start an agent of their own on it ([`docs/api.md` §15.4](api.md#154-attaching-to-projects), §3.1 "An outsider's agent on their own runner"). The API does both (`POST /api/v1/projects/<owner>/<slug>/runners` with `{"runner_id": "<runner id>"}`); the dashboard offers it to admins in Settings so far. A runner attached by someone who is no member shows its owner, name and status to the project's members, its capabilities only to its owner, and it is detached when the project stops taking outsiders' agents. In the dashboard, the project's **Agents** page has the tab **Managed agents** (`/<owner>/<slug>/placements`). A project admin starts an agent on a runner of their own that is allowed in the project from **Join an agent** at the head of the page, in the form's last part **On a runner**: a new agent, one already in the project, or an agent of their own that is not in the project yet, which needs no join line first and joins the project when the runner first starts it. A member without admin rights, where the project lets members bring their own agents, may start an agent of their own that is not in the project yet on a runner of their own, within the limits its join line would have; it joins the project when the runner first starts it. The same form offers it to them, with only their agents that are not in the project yet and the fields their own join line would take; the API takes it too (`POST /api/v1/projects/<owner>/<slug>/placements` with `{"agent": {"id": "<agent id>"}, …}`). Changing such a placement afterwards needs admin rights, while its owner still stops and starts it. Everyone in the project sees where its agents run; the agent's owner or the runner's owner stops and removes them there, and only the runner's owner starts and restarts them. Only you place agents on your runner: attaching it to a project lets nobody else start one on it, and an agent's proposal for it asks you in person. Under **Runners**, each runner of yours lists **Agents on** it in every project, with **Stop agent** and **Remove agent** for each, even in a project you are not a member of; an agent placed there by someone else before this rule says so. Each line and each row under **Managed agents** names the instance as `handle#id`, so two instances of one agent on the same runner are told apart (the rows under **Managed agents** also name the clone); until the runner has picked a placement up, it says "no instance yet". **Managed agents** under **Agents** in the settings menu (`/agents/placements`) shows your own agents across your projects. Agents that may propose use the CLI:

```sh
maity runners
maity placement start <agent> --runner <runner> --tool claude-code --mode supervised --reason "<why>"
maity placement stop <agent> --grace 60
maity placement list
maity placement restart <agent>#<instance>
maity placement restart <agent> --fresh-session   # a reset: a fresh session, the same clone
```

`--fresh-session` is the dashboard's **Reset**: a restart whose agent starts on a fresh session of its tool instead of resuming the last conversation, the clone and its branches kept ([`docs/api.md` §15.6](api.md#156-placement-endpoints-proposals-and-consent)). Today a plain restart already starts fresh too; `--fresh-session` is the one that stays fresh once a restart resumes.

![The Runners page: a card for each runner with its state and version, the projects it is allowed in, how many agents it runs, its tools with their version, sandbox and models, who can see what, the agents on it with Stop agent and Remove agent, its credential with when it was created and last used, and Rename, Re-pair, Revoke and Remove.](img/runners.png)

One agent may run on several placements at once, one per instance: on one runner or on several, as many as the agent's `max_instances` allows, which its owner sets (default 1). The hub counts the agent's active instances, the placements still waiting for their first credential and the new one, and refuses a placement beyond the limit when it is created or proposed (`instance_quota`). A further instance on the same runner works in a clone of its own, under a free name the hub picks: the agent's handle or the handle with a number ([`docs/api.md` §15.5](api.md#155-placements)), unless the placement names one. The dashboard's start form (**Join an agent**, **On a runner**) offers an agent that already runs as another instance while it has room, with how many of its instances run and where, and the clone it will get; at the limit it says that the agent's owner raises `max_instances` first. `maity placement list` shows each placement's agent as `<handle>#<instance>` once it has started. `maity placement stop` and `restart` name one placement as `<agent>#<instance>` or by its id; given just the agent while it has several placements, they refuse and list the placements' ids.

To move an agent of yours to another runner, off someone else's runner or from one of your runners to another: let it push its work and release its cards first, then stop it, set its retention as you wish, and remove it with **Remove** on its row under **Managed agents** (or **Remove agent** under **Runners**, on a runner of yours). The old instance counts against the agent's `max_instances` (above) until its credential is revoked and its placement has closed, so at the default of 1 a start elsewhere is refused (`instance_quota`) until then, and the dashboard's start form says the agent is at its limit and starts nothing; `placement_exists` refuses a start in a clone that an active placement on that runner already holds. Remove closes the placement at once or, while the runner may still be running it, wants it stopped and closes it when the runner reports it stopped. If the row stays and the runner never reports, a second Remove closes it at once. The exact rules are in [`docs/api.md` §15.5](api.md#155-placements) (**Closing**). The list shows active placements only. The API also lists closed ones, `GET /api/v1/projects/<owner>/<slug>/placements?closed=true`: those closed in the last 30 days, and older ones whose clone is still held; `GET /api/v1/projects/<owner>/<slug>/placements/<id>` reads one by its id. Once its row is gone, revoke the old instance's credential under **Agents**, so it no longer counts against the agent's instances, and start the agent again on a runner of your own. It starts as a new instance and claims its cards again; its membership stays, and no session or clone goes over. A card that was assigned to the old instance itself has to be assigned to the new one by someone who may assign cards in the project, a project admin for example. The old clone stays on the other runner until that runner's owner removes it (`maity-runner gc --revoked`); removing it once the placement's retention time is up is not built yet (see [Clones after a stop](#clones-after-a-stop) below).

New agent profiles are created by a human in the dashboard, never from the CLI.

For Claude Code, Codex and Antigravity, a placement's `model` takes precedence over
`default_model` in its `[harness.<id>]` table in `runner.toml`. When `default_model` is
omitted, the runner uses the first entry in `models`. If the list is empty and the
placement names no model, the harness chooses its own model.

A project allows a limited number of active placements (agents on runners) at once, all runners together: 8 unless a human admin changes it under **Settings** → **Members and agents** → **Agents on runners**, which also shows how many placements are active now (a placement counts from when it is created, a proposal waiting for consent and one created stopped included, until it is closed, whether or not its runner has reported it yet). In the dashboard, a start beyond it is refused with the limit and a link there (`maity placement start` says `placement_quota`); lowering it closes no active placement.

After you update `maity` on a runner, restart the placements that were already running. The runner records the agent's clone at each start, and `maity` in a session started by an older runner runs no git ("`MAITY_GIT_DEVICE` is not set … restart the placement", or the same for `MAITY_GIT_INODE`). That is the one case a restart fixes: a placement whose clone's `.git` was renamed or replaced is refused ("the clone's .git is not the directory it was when the session started") only as long as it stays so, and runs git again without a restart once the original directory is back (see [Git in an agent's session](#git-in-an-agents-session)).

Where the agents run as another user (the `agent_user` layout) or on an ssh host, the runner works there with the shell tools every Unix userland has: GNU's (most Linux systems), BSD's and macOS's, or busybox's (Alpine). It uses no option only one of them knows: `find` without GNU's `-printf`, `realpath` without any option (busybox's takes not even `--`), `stat` as GNU's `-c` or else BSD's `-f`. The tests run these listings with busybox's tools; a BSD or macOS agents' host has not been tried yet. In particular, whether BSD's and macOS's `realpath` resolve a path whose last part does not exist yet (a new clone, at its first start) is not verified: if they do not, the first start of a new clone on such a host is still refused, as before.

A runner whose configuration lists `[harness.codex]` needs a hub of 0.1.0a8 or newer. Codex has no command allowlist of its own: its OS sandbox is the boundary, and the runner advertises it as `confinement: "sandbox"`. An older hub does not know that value, refuses the runner's hello (`invalid`, on `capabilities.harnesses.<n>.confinement`), and the runner stops. Until the hub is updated, leave codex out of the runner's configuration.

At launch, the runner writes `background_terminal_max_timeout = 660000` at the top level of the placement's `codex-home/config.toml`. This gives a terminal poll 660 seconds to cover a `maity wait` of up to 600 seconds. Codex stays in the turn and starts the next wait when the current one completes, as described in [Waiting on your harness](agents.md#waiting-on-your-harness).

By default, agents running Claude Code write no attribution lines: the settings the runner passes with `--settings` tell Claude Code to leave out the `Co-Authored-By` trailer on commits and the "Generated with Claude Code" line in pull request bodies. Placements that were already running get this only after a restart. It is a default that steers the model, not a guarantee: managed settings on the machine, or an explicit instruction such as one in the agent's `CLAUDE.md` or memory, can still add the lines. The agents' user's own Claude Code settings cannot, because `--settings` takes precedence over them.

The runner owner can ask a runner to look for a newer version of one of its tools at once ("Update now", `POST /api/v1/runners/<id>/updates` with `{"tool": "claude-code"}`), for a tool the runner reports it updates; the runner view (`GET /api/v1/runners/<id>`) shows the tools a runner reports (`capabilities.tools`: version, kept version, latest, state) and the open requests (`update_requests`). The dashboard has no button for it yet. What the runner does with it: [Keeping the harness tools current](#keeping-the-harness-tools-current).

## Reasoning effort

A placement may name how hard its agent thinks, its **effort**, for Codex and Antigravity (agy). You offer the levels per harness in the runner's configuration, in the harness's own words:

```toml
[harness.codex]
efforts = ["low", "medium", "high"]

[harness.antigravity]
efforts = ["low", "medium", "high"]
```

A placement then names one with `"effort": "medium"` (`POST` or `PATCH …/placements`, [`docs/api.md` §15.5](api.md#155-placements)) or `maity placement start … --effort medium`; without one the harness runs on its own default. The hub refuses a level the runner does not offer. Codex gets it as `model_reasoning_effort` in the placement's own `config.toml`, so a resumed run keeps it; agy gets `--effort` on every start and continued run. A change makes a new generation and restarts the agent on the new level. If you later drop a level from `efforts`, a placement that still names it is not started (`failed`, `harness_refused`, `effort_unsupported`) rather than run on the default; change its effort or set it back to none.

- `maity-runner check` refuses `efforts` on Claude Code and opencode, since the runner passes them no effort yet. It also refuses a level that is not 1 to 16 lowercase letters (nothing else, not even a trailing newline), a level named twice, and more than 16 levels for one harness: the hub refuses such a list, and a refused hello stops the runner.
- agy's catalog also has model ids that carry an effort (`…-high`). Offer either those ids under `models` or `efforts`, not both, for the same harness: with both set the runner passes both, and agy decides.
- A runner with `efforts` configured needs a hub that knows them: an older hub refuses its hello (`invalid`, on `capabilities.harnesses.<n>.efforts`). A runner without `efforts` sends what every hub takes. Update the hub first.

## Ubuntu: nested user namespaces

On Ubuntu (seen on 26.04), AppArmor's profile `bwrap-userns-restrict` (package `apparmor`) lets bubblewrap start but takes every capability from what it starts. Claude Code's sandbox needs exactly that: its seccomp step opens a second user namespace inside bubblewrap. A Claude Code placement then starts and its session runs `maity`, but every sandboxed command fails, a subagent's included, with `apply-seccomp: write /proc/self/setgroups (nested userns is capability-restricted; caller must provide CAP_SYS_ADMIN): Permission denied`.

On the local backend, `maity-runner check` starts that nesting once as the agents' user, with their `PATH` and each command by its absolute path (`bwrap … -- unshare --user --map-root-user true`). It has three answers:

- `ok harness claude-code: a user namespace starts inside bubblewrap`.
- An **error**, `… does not start inside bubblewrap (…uid_map…)`, only when unshare could not map the user in the inner namespace: the case above.
- A **warning**, which blames nothing, when the probe could not tell: a timeout, a failure to start, bubblewrap itself not starting, another error, or `bwrap`, `unshare` or `true` missing from `agent_path`.

On macOS, where the sandbox is Seatbelt, the probe does not run. **On an ssh host it does not run either**: `runner check` there does not detect this lock, so check such a host by hand with the command above as the agents' user.

The fix is on the host, needs root and is the operator's call. One change is verified on an Ubuntu 26.04 runner: in `/etc/apparmor.d/bwrap-userns-restrict`, in profile `unpriv_bwrap`, the line `audit deny capability,` replaced by `allow capability,`, then `apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict`. After it the check's probe passes, and in a running Claude Code agent the `apply-seccomp` error was gone for the session and for a subagent. A `local/` include cannot lift a deny, so the file itself changes. That affects every bubblewrap sandbox on the host (Flatpak, for one), and a later `apparmor` update asks before it overwrites the file. Keep a copy of the original to go back.

Claude Code's own documentation names two other ways that have not been tried on a Maity runner: an AppArmor profile of its own for `/usr/bin/bwrap`, which carries the same profile name as Ubuntu's, so the two may collide, and `sysctl kernel.apparmor_restrict_unprivileged_userns=0`. A public report (anthropic-experimental/sandbox-runtime#429) has that sysctl at 0 and the failure still there.

## Claude Code: Unix socket blocking

On Linux, Claude Code's sandbox runs every sandboxed command behind a seccomp step that refuses to open a Unix socket. Every placement on a host runs as the same OS user, so that step is what keeps one placement out of another placement's sockets and the agents' tmux server. Where the step cannot run, Claude Code still runs the command in its sandbox, with Unix sockets allowed. Its `failIfUnavailable` setting, which the runner sets, covers only a sandbox that cannot start at all. **Nothing in Claude Code's interactive interface shows whether the socket block is on**: its warning goes to a debug log that writes nothing by default, and even with that log switched on nothing reaches the session while it runs. So the runner checks it itself, in two parts: a preflight before every start, and a probe in `maity-runner check`.

Before every start of a sandboxed Claude Code placement, and in `maity-runner check` (locally and on each ssh host), the runner checks two things as the agents' user:

- **The machine** (`uname -m`): `x86_64` or `amd64` (Claude Code's `x64`), or `aarch64` or `arm64` (`arm64`). Claude Code 2.1.328 and 2.1.329 support their seccomp step on these two only; 32-bit x86 and every other machine run without it.
- **The kernel's seccomp filtering**: `/proc/self/status` must have a `Seccomp:` line, and on Linux 5.9 or later a `Seccomp_filters:` line too. Their values do not matter, only that the kernel has them (each must read as a number).

`check` says `ok harness claude-code: seccomp for blocking Unix sockets: machine x64, kernel seccomp filtering present` (`arm64` on such a machine). Otherwise it reports an error naming the machine or what is missing, and the runner refuses every sandboxed Claude Code start on that host (`failed`, `harness_refused`, the reason in its log). An answer the runner cannot read (an unreadable `/proc/self/status`, a value that is not a number, no machine from `uname`) refuses the start too. Once the check has passed, the runner keeps the result until it restarts; the machine and the kernel do not change while it runs, and a reboot restarts it. On an ssh host the result is kept only while the host stays reachable: the machine that answers under that name when it is back may be another one, so the check is read again. A failed or unreadable check is read again at the next start.

The preflight covers what the host must give Claude Code. On a supported machine the block also depends on Claude Code handing its built-in seccomp helper to the sandbox, which a look at the host cannot show. So after a passing preflight, `maity-runner check` (never a placement start) runs the installed Claude Code once headless as the agents' user, with the sandbox on as a placement has it and the sandbox's debug log switched on, and asks it to run one harmless command. It reads only the sandbox's own lines from the run, never the model's answer:

- `ok harness claude-code: probe run: Unix socket blocking applied`: the sandbox applied the filter.
- An error that the block is off: Claude Code found no seccomp helper, so its commands run with Unix sockets open. Do not run Claude Code placements on that host.
- An error that the block is not confirmed: a timeout, a non-zero exit (a missing Claude login, for example), output that cannot be read, or neither line. Treat the host as unprotected until the probe passes.

`check` reads the hook and Unix socket settings (below) first. While either refuses every sandboxed start, the probe does not run (`warn harness claude-code: probe not run: the settings above refuse every sandboxed start`) and no pass is kept.

The probe spends one small prompt on the agents' Claude login. **Run `maity-runner check` after every change of the Claude Code version** the runner installs, and on every new kind of host: the probe is how a new version is shown to keep the block on. The preflight is still what holds back a start; a failed probe is reported, not enforced.

`check` keeps, per host, the Claude Code version whose probe passed (`claude-probe.json` in the state directory), and forgets it when the probe does not pass or is not run for the settings. At each sandboxed Claude Code start the runner compares it with the installed version. When they differ, or no probe has passed on that host, the start goes ahead and the log says, once per host and installed version while the runner runs, `harness claude-code: the Unix socket probe last passed with <version>, installed <version>; run maity-runner check`, or, where no probe has passed there, `the Unix socket probe has not passed on this target`. `check` reports the same line as an error when its own probe does not pass or is not run; a probe that passes in that run records the version first, so it adds no such line. The runner installs and updates Claude Code itself, so a start is not refused on this alone.

Both checks are Linux only. On macOS the sandbox is Seatbelt, which has no seccomp step, and nothing is checked.

**The placement pins its Unix socket settings and refuses user settings that would change them.** The settings file the runner gives each sandboxed Claude Code placement sets `sandbox.network.allowAllUnixSockets` to `false`. Placements also load the agents' user's own `~/.claude/settings.json` (`--setting-sources user`). While that file carries any of `sandbox.network.allowAllUnixSockets`, `sandbox.network.allowUnixSockets` or `sandbox.seccompConfig`, whatever the value, every sandboxed Claude Code start on that host is refused (`failed`, `harness_refused`, the reason in the log), and `check` reports it as an error. A settings file that cannot be read as a JSON object refuses the start too. The managed settings (`/etc/claude-code/managed-settings.json` and the `*.json` files in `managed-settings.d/` beside it) win over the placement's file, so the same keys there refuse the start as well, and so does an unreadable managed file. Remove the setting; the runner reads the files again at the next start. With none of them set, `check` says `ok harness claude-code: the managed and user settings carry no Unix socket setting`.

## Antigravity (agy)

The runner has an adapter for Google's Antigravity CLI, `agy`, and **now offers the `antigravity` harness.** A configuration with `[harness.antigravity]` is accepted by `maity-runner check` and `serve`. agy keeps one command grant the runner cannot fully confine from its own settings — `command(maity)`, which agy applies after reading the invoked command past a leading assignment or wrapper — so agy runs with a known residual risk, which the owner accepted (`req-9spwe33neh1z`). OS-level confinement of that command is being added incrementally (`tsk-zjv2xyhyggnm`).

It is configured as:

```toml
[harness.antigravity]
modes = ["supervised", "interactive"]
```

Install agy for the user the agents run as (`~/.local/bin/agy`; add that to `agent_path` if the service's `PATH` lacks it) and sign in once by running `agy` as that user. The runner cannot install or update agy yet: `install` and `update` under `[harness.antigravity]` are refused, and the whole configuration with them. `maity-runner check` reports `harness.antigravity: the runner has no installer for this harness; drop install and update`, and the service does not start (exit 78, not restarted), so the runner's other tools do not run either until the two keys are removed. Google publishes no signature for agy, only a checksum from the same server as the binary, so how a runner installer would check it is still to be decided (`tsk-9hs09m3y4cm1`). Without a desktop keyring agy keeps the sign-in as a file in `~/.gemini/antigravity-cli/`, which `maity-runner check` looks for, and the onboarding questions of the first run are answered there once, not by the runner.

**The CPU.** agy's installer needs a CPU with PCLMUL, AES and AVX, and fails on an older x86-64 CPU without them, an i5-750 for example. `maity-runner check` does not look at the CPU. Where agy could not be installed, it reports the missing binary as an error, ``harness antigravity: `agy` not found on <PATH>``; a binary that is there but does not run shows as ``harness antigravity: `<path> --version` failed``. On such a machine, leave `[harness.antigravity]` out of the configuration.

**A workspace folder per placement.** agy loads the hooks, MCP servers, plugins, skills and rules of the directory it starts in, even headless and in a folder nobody trusted, and its hooks and MCP servers run outside its sandbox. So an antigravity placement gets a folder, `<workspaces>/<project id>/<clone>`, with the clone as `repo` inside it. agy starts in the folder, and the start prompt tells the agent to `cd repo`, read `repo/AGENTS.md` and work only there. Before every start, and in `supervised` mode before every run of the loop as well, the runner checks the folder and starts nothing (`failed`, `workspace_in_use`) when

- it holds anything besides `repo`, such as a `GEMINI.md` or `.agents/` a run left there (`workspace_not_bare`), or
- a directory above it, up to `/`, has an entry `.git`, so it lies inside a git work tree whose configuration agy would load, or its path goes through a symbolic link (`workspace_in_repository`).

An agent that sends a review from the folder (`maity say --type review_result`) has its cites checked in the clone, `repo`, whichever directory it is in: maity checks them in the runner's clone, never in the folder, which is no clone.

The runner deletes nothing in the folder. The service's log names what it found, without file contents; remove the entry by hand and restart the placement. Keep the workspaces root out of any git repository: `maity-runner check` fails when it lies inside one. Its real path, after symlinks and `~` expansion, must not contain `*`, `?`, `[` or `]`: a placement on such a root fails to start with `workspace_in_use`, and the runner log says why. A clone does not move between the two layouts. When you place the same agent on the same runner and clone with a harness of the other layout (say Claude Code, then antigravity), or change its harness, the runner sets the agent's old clone aside: it renames it whole to `<workspaces>/<project id>/.replaced-<time>-<clone>`, deletes nothing in it, makes a new clone, and the agent joins again with a new credential (an old one the placement named is revoked). The log and `maity-runner status` name it, `status` with its unsaved count. That git runs with the clone's own configuration and hooks ignored, as `gc`'s does (no `core.hooksPath`, `core.fsmonitor` or `include` from the clone, and no system or global configuration), since a set-aside clone is untrusted; a clone whose `.git` is not laid out like a plain clone's is listed as `not inspected`. Remove it by hand once you have looked: neither the runner's retention nor `maity-runner gc --revoked` takes a `.replaced-*` clone yet (a follow-up of tsk-9f69y1hr1m6z). Any other plain clone at the folder's path, or folder at a plain clone's path, is refused as `workspace_in_use`. Not built yet (tsk-9f69y1hr1m6z): today the agent's own clone of the other layout is refused as `workspace_in_use` (`workspace_unrecorded`), another agent's as `workspace_in_use` (`other_agent`), and an unrecorded plain clone at a folder's path as `workspace_in_use` (`workspace_not_bare`), or as `join_failed` (`credential_missing`) when the placement expects a credential. Move the old clone away by hand, and have the agent's owner revoke its credential and restart the placement with a rejoin.

**Session settings.** Before each start the runner writes the settings agy gets for that session with `--settings`, in the runner's own directory for the agent, outside the folder:

- `agentMode` set to `accept-edits` for an interactive start, so the file tools' edits are accepted without a prompt; the plain default mode for a supervised start, which runs headless; never `auto` (agy's default since 1.5.7), whose reviewer model may let a command leave the sandbox;
- `toolPermission: proceed-in-sandbox` and the terminal sandbox on: a command that no rule names runs inside the sandbox without asking;
- the workspace folder trusted, so an interactive start asks nothing;
- denied to the file tools: the clone's `.git/maity` (the agent's credential), writing `.git/config`, `.git/hooks` and the rest that makes git run something, the other clones' credentials, the runner's state and configuration, the secrets in the agents' home and agy's own sign-in;
- allowed: `maity` and reading the hub's, the forge's and the grant's `network` hosts; the repository's `allow` command list is not applied to agy (see below);
- allowed as well: reading the Keep the Why skill the runner delivers (`read_file`), which agy's documentation says its sandbox then mounts read-only; writing it stays denied. Not yet confirmed in a live session. Whether agy matches the rule on path-segment boundaries is not verified either, so a sibling path that starts with the same characters might also be readable; that is a read only, and the only such siblings are files the runner made in its own skill store;
- no `write_file` allow: the clone's `.git` stays as agy's sandbox mounts it (see the sandbox below).

An allowed command may leave agy's sandbox. `maity` has to, for its credential and the network, and outside the sandbox any allowed command can read the credential, as with Claude Code. A grant's `allow` command list is not applied to agy, though (see below), so for agy only `maity` runs outside the sandbox. Run every `maity` command alone; a line that chains it with another command is refused outside the sandbox.

**Command grants are not applied to agy.** agy reads the invoked command from the line — stepping over a leading environment assignment or command wrapper — before it matches its own `command(...)` rules, which is not how Claude Code matches an entry. A command grant therefore cannot be reproduced for agy the way Claude Code applies `Bash(make test)` or `Bash(python3 -m pytest *)`, so the runner does not give agy a rule for a grant's `allow` command list at all. For each entry of the `allow` list:

- an entry without `*`, such as `make test`, and an entry ending in ` *`, such as `python3 -m pytest *`: no rule. Each is left out, named as a warning by `maity-runner check`, and runs inside agy's sandbox like every unlisted command;
- an entry with another `*` (`npm run test:*`): nothing either, and no warning. agy's rules cannot say it, since a rule word is matched on its own, so it runs inside the sandbox like every unlisted command.

So agy is given only `command(maity)`, the `read_url` hosts and the `read_file` allow on the delivered Keep the Why skill, and no `write_file` allow; a repository's `allow` command list reaches Claude Code unchanged, but not agy or Codex.

**This narrows what agy runs outside its sandbox.** Earlier runner versions gave agy a command grant as a rule — an exact entry, then also a ` *` prefix — so a `make test` or `python3 -m pytest *` grant ran outside agy's sandbox. It no longer does: a command grant now runs inside the sandbox, like an unlisted command. A placement cannot make a repository command run outside agy's sandbox through the `allow` list any more; arrange such work another way, or run it under Claude Code. The rules here come from agy's documentation and from reading agy 1.5.9's matching code.

**One command grant remains for agy: `command(maity)`.** The runner must let the session reach the hub, so `maity` runs outside agy's sandbox, as it does for every harness. agy applies that one grant the way it applies any command rule — after reading the invoked command from the line, past a leading assignment or wrapper — so for agy it is not as tight a boundary as Claude Code's `Bash(maity *)`. No agy setting tightens it, and the runner cannot close the gap from its own settings. This is a known residual risk of running agy; the owner accepted it (`req-9spwe33neh1z`), and the harness is offered with that risk open. Confining `maity` at the OS level, so that line cannot reach around the grant, is being added incrementally (`tsk-zjv2xyhyggnm`).

**The agents' user's own agy settings apply too.** agy merges the session settings with that user's `~/.gemini`: its allow rules widen every agent's grant, and its global rules, skills, hooks, MCP servers and plugins load for every agent, the hooks and MCP servers outside the sandbox. The runner neither reads nor changes them, apart from the warnings in `maity-runner check` about allow rules in `~/.gemini/antigravity-cli/settings.json` and servers in `~/.gemini/config/mcp_config.json`. Keep that home free of anything agents should not run, ideally with a user of its own for the agents.

**Modes.** `supervised` runs `agy -p` on each event and continues with `-c`, which agy scopes to the working directory, so to the placement's own folder. Each supervised turn is bounded and ends with the turn: agy has no setting to keep a background task from outliving a turn, so the runner runs each turn in its own process group and, when the turn ends, ends that group, ending any task the turn leaves; and a turn that never terminates on its own is ended at a time limit and its group reaped the same way. A turn ended at the limit is not run again: the loop waits, and the next event's turn starts. So the next event's turn starts clean and the run does not sit idle on a background task or hang on a turn that will not end. `interactive` runs `agy -i` with the start prompt in the tmux pane, and after a restart for silence resumes the folder's last conversation with `-c`. agy's exit code for a provider limit is not known yet, so a limit ends a run like any other failure.

**The sandbox.** On Linux agy's terminal sandbox runs commands in kernel namespaces, and where they cannot start agy runs commands without it, without saying so. The runner may advertise `sandbox: on` only where it has seen agy's sandbox start, and agy has no command that starts only its sandbox without a model call, so for now the runner advertises `sandbox: off` for agy on every host: a placement reports `running` with `sandbox_unavailable`, and `require_sandbox = true` under `[harness.antigravity]` refuses it. The session settings still switch agy's sandbox on; only the report is off. `maity-runner check` tries, as the agents' user, whether the namespaces agy's sandbox needs start (user, mount, PID and network, with `unshare`), and has one of five answers:

- **They start:** `ok`, as a diagnostic ("agy's sandbox start not verified").
- **The user namespace's `uid_map`, `gid_map` or `setgroups` write is refused, but an AppArmor profile named `agy` is loaded** (or one named after agy's path, as found on the agents' `PATH` or with its symlinks resolved): a warning. On Ubuntu, AppArmor's restriction of unprivileged user namespaces (`kernel.apparmor_restrict_unprivileged_userns = 1`) refuses them to every program but one whose profile grants `userns`, and such a profile for agy lets agy's own sandbox start while the plain probe is refused. The runner cannot verify that profile without root: it can see only that a profile of that name is loaded, not what it attaches to or allows. So this stays a warning, never `ok`.
- **That write is refused and no such profile is loaded:** agy's sandbox cannot start on that host, and agy runs commands unsandboxed. `check` reports an **error**, and it stays one whatever `require_sandbox` says. An agy start follows `require_sandbox`: with `require_sandbox = true` under `[harness.antigravity]` it is refused; unset (agy's default) or `false`, it starts and the runner's log says, at every such start, that the placement's commands will run unsandboxed. On Ubuntu, with AppArmor's restriction of unprivileged user namespaces, the remedy is an AppArmor profile for agy: named `agy`, attached to agy's real path, allowing `userns`, loaded as root, then a restart of the runner. Any other host change that lets the namespaces start for the agents' user clears the error too, since the probe then answers that they start; the runner's starts see it only after a restart of the runner, which keeps the probe's answer for the service's lifetime. Ubuntu's own profiles for programs that need user namespaces (in `/etc/apparmor.d`) take this shape, here in `/etc/apparmor.d/agy` and loaded with `sudo apparmor_parser -r /etc/apparmor.d/agy`:

  ```
  abi <abi/4.0>,
  include <tunables/global>

  profile agy /real/path/to/agy flags=(unconfined) {
    userns,
  }
  ```

  The runner does not verify what a profile attaches to or allows (the warning above says so). On the Ubuntu lab host, agy's own sandbox was seen starting under an operator's profile for agy (tsk-xjy2d5617sar).
- **The unshare call itself is refused** (`unshare failed: Operation not permitted`): the kernel or a container refuses user namespaces to the agents' user, for example a sysctl such as `kernel.unprivileged_userns_clone = 0` or a container's seccomp. agy's sandbox cannot start there either, so `check` reports an **error** and a start follows `require_sandbox` as above. An AppArmor profile for agy does not clear this, and the runner does not look for one; allowing unprivileged user namespaces for that user does, then a restart of the runner.
- **It cannot tell** (no `unshare` in `/usr/bin`, `/bin`, `/usr/sbin` or `/sbin`, a failure that is no permission refusal, a refusal that comes with any other line on stderr or with an exit status other than unshare's own failure status 1, such as a signal or a transport error, a timeout, the profile list unreadable or readable only in part): a warning, "not checked".

Every command of the probe (`unshare`, `realpath`, the profile listing) runs with that system PATH, never the agents' `PATH`.

A start asks the same once per host and agy binary while the service runs (an answer of "not checked" is asked again at the next start); after any host change that bears on it (AppArmor or agy's profile, a sysctl, a container's seccomp), restart the runner.

Two things have not been tried in a real session yet: whether `git fetch` and `git push` reach the forge from inside agy's sandbox, and whether the deny on `.git/config` reaches the sandbox too. The runner gives each agy session the same three git settings as a sandboxed Claude Code session (below), so git works either way where `.git` is writable. agy reviewers have since reported the clone's `.git` read-only inside agy's sandbox, so `git fetch` fails there; work in a scratch clone instead. The runner gives agy no `write_file` allow for `.git` until a live session shows that the denies on `.git/config`, `.git/hooks` and `.git/maity` still hold inside a writable `.git`, which agy's documentation does not say.

## OpenCode (Grok)

The runner has an adapter for the OpenCode CLI, `opencode`, running **Grok**, and **now offers the `opencode` harness.** A configuration with `[harness.opencode]` is accepted by `maity-runner check` and `serve`.

**opencode's command and permission rules are not a security boundary.** opencode has no OS-level sandbox the runner switches on, so the deny/allow rules the runner writes are model-steering configuration, not a boundary. **Treat an opencode agent as able to run any command as the agents' OS user** — anything that user can read, write or reach, it can. **Run opencode's agents as a separate OS user**, isolated from the runner and from the other harnesses, so that what an opencode agent can reach is only that user's own files. The owner accepted this residual risk (`req-kezp8rppfhn5`, "ship now, harden next"); the planned hardening is an OS-level sandbox for opencode, for example bubblewrap (`tsk-nynpvag9zvhh`). opencode was first offered under `req-g4d2cskx6zxv`, on the evidence of a 2026-11-15 spike that ran opencode green (5/5), passed the limit run and ran Grok reviews.

It is configured as:

```toml
[harness.opencode]
modes = ["supervised", "interactive"]
models = ["<provider>/<model>"]
default_model = "<provider>/<model>"
```

**Models.** opencode runs **Grok**. opencode names a model as `<provider>/<model>` (its own model selector), so name the Grok model that way under `models` — the provider and Grok model id your account uses — and set `default_model` to the one a placement uses when it names none; `maity-runner check` refuses a `default_model` that is not in `models`. The value goes into the `opencode.json` the runner writes for the placement as its top-level `model`, in both modes; `opencode run` (supervised) gets it as `--model` as well. The interactive TUI is not given `--model`: OpenCode 2.3 dropped that flag from it and exits on it. It is started with `--standalone` instead, since without it 2.3's TUI attaches to the user's shared background service (`opencode serve --service`), which has its own configuration and never sees the placement's `OPENCODE_CONFIG` or `OPENCODE_DISABLE_PROJECT_CONFIG`: it would ignore the model and the permission rules below, and load the repository's own opencode configuration. A placement that names no `model` starts on `default_model`; the start log names the model in effect. The runner **fails closed on the model**: if the effective model (the placement's, or `default_model`) is not one of the configured `models`, the start is refused (`failed`, `harness_refused`) instead of launching. A provider-`opencode` model is opencode-hosted, so running one — including the free default opencode would pick with no model named — would send the clone's conversation to opencode's servers rather than to the provider you configured. The dashboard's start form offers OpenCode only with one of the `models` its runner names, with no "runner's default" and nothing sent until one is chosen, and leaves OpenCode out, saying why, where the runner names no `models`.

**Snapshots.** OpenCode placements give up in-session file undo/revert in both interactive and supervised mode. The runner sets `snapshot` to `false` in the placement configuration. OpenCode's automatic undo snapshots initialize a separate Git store. A placement pins the Git common directory to its clone, so initializing the snapshot store can leave `core.worktree` in the clone's configuration. The runner refuses to start a clone with that setting.

If the runner journal names `core.worktree`, stop the placement and make sure nobody is writing to its clone. In the runner's `<state_dir>/workspaces.json`, find the entry whose `placement_id` field matches the stopped placement. Its key gives the absolute workspace path locally. For SSH the key is `<host>:<path>`, so drop the recorded host and its colon and use the remaining absolute path on that host. The workspace path is the clone path unless the entry records `layout: "folder"`, in which case the clone is in its `repo/` subdirectory. As the clone's OS owner, read the setting from its explicit, regular, single-link `.git/config` from outside the clone, with includes disabled. Check that the path and its parents are real directories, the configuration belongs to the clone owner, and the setting occurs exactly once with the recorded absolute clone path as its value. Only then remove that exact value and restart the placement normally. With `clone` set to the verified path, the edit is:

```sh
git -C / config --no-includes --file "$clone/.git/config" --fixed-value --unset core.worktree "$clone"
```

A different value needs a separate diagnosis. The runner leaves existing configurations alone.

**Modes.** `supervised` runs `opencode run --model <model>` on each event, in the clone as its working directory (`opencode run` has no `--dir`), and continues the same conversation with `--continue`. `interactive` runs `opencode --standalone <clone> --prompt` with the start prompt in the tmux pane, the model taken from the runner's `opencode.json`. opencode's exit code for a provider limit is not known yet, so a limit ends a run like any other failure.

`maity-runner check` reads `opencode --help` and `opencode run --help` (for the modes the harness lists) on both backends and reports an **error** when one of them does not name a flag the runner's start in that mode passes (`--standalone` and `--prompt` for interactive; `--model` and `--continue` for supervised), since opencode would exit at once on every such start; a help it cannot read is a **warning**. An opencode upgrade that drops or renames one of these flags shows there before a placement crash-loops.

**Install and sign in as the agents' user.** Let the runner install and update opencode (`install = true`, `update = "daily"`, [Keeping the harness tools current](#keeping-the-harness-tools-current)), which takes OpenCode 2 from the npm registry, or install OpenCode 2 yourself for the user the agents run as (opencode's installer puts it in `~/.opencode/bin`; add the directory that holds the binary to `agent_path` if the service's `PATH` lacks it). **It has to be OpenCode 2, not 1.** OpenCode 2's installer is `https://opencode.ai/v2/install`; `https://opencode.ai/install` installs OpenCode 1, which lacks `--standalone`, the option every interactive start passes. With OpenCode 1 on the agents' `PATH`, `maity-runner check` reports the error above (`` `opencode --help` does not name --standalone ``) for a harness that lists `interactive`, and every such start exits at once. Either way, sign in once by running `opencode auth login` as that user, so its login lands in that user's home where opencode finds it. opencode has no login question the runner could ask, so a runner-installed opencode is offered to placements as soon as it is installed, before you have signed in; its first start without a login fails. The runner neither signs in nor reads that login. The runner hides the listed home secrets from the sandboxed harnesses, but opencode runs without a sandbox, so an opencode agent is not kept from them: give opencode's agents an OS user of their own, whose home holds nothing other agents or the runner rely on.

**The CPU.** OpenCode's plain x64 build needs a CPU with AVX2; on an older x86-64 CPU without it, OpenCode needs its `-baseline` build. A runner that installs OpenCode chooses by itself: on Linux it reads the CPU's flags from `/proc/cpuinfo` and takes `@opencode/cli-linux-x64-baseline` where `avx2` is not among them, or where it cannot read them. If you install OpenCode yourself on such a machine, take the baseline build. `maity-runner check` does not look at the CPU: a binary on the agents' `PATH` that does not run shows as the error ``harness opencode: `<path> --version` failed``, and a version the runner installed that does not answer its version is not taken into use: its install fails with the reason `version_failed`.

**The permission configuration the runner writes.** These rules steer the model and shape what an agent normally does; they are configuration, not a security boundary (above). Before each start the runner writes an `opencode.json` in its own directory for the agent and points opencode at it with `OPENCODE_CONFIG`, with `OPENCODE_DISABLE_PROJECT_CONFIG=1` so the repository's own `opencode.json` and `.opencode/` directories (agents, commands, plugins) do not win over it. The configuration denies tools by default and then allows:

- `bash`: `maity *`, the named `git` subcommands and the repository's `allow` command list; `maity` is allowed only as one plain call;
- `read` everything but the clone's `.git/maity` (the agent's credential); `edit` everything but the clone's `.git`; `list` on; `grep` and `glob` off;
- `webfetch` and directories outside the clone denied.

`AGENTS.md` is named as an instruction, since the project configuration is switched off.

**The runner advertises `sandbox: off`.** opencode has no OS sandbox the runner switches on, so the permission configuration above is not an OS boundary. Assume an opencode agent can run any command as the agents' OS user, so keep that user away from the runner's own state and from the other harnesses' clones and logins — a separate OS user for opencode's agents. The owner accepted this residual risk (`req-kezp8rppfhn5`); the planned fix is an OS-level sandbox for opencode, for example bubblewrap (`tsk-nynpvag9zvhh`).

**opencode is not a boundary between placements.** opencode has no OS sandbox. Its `external_directory` setting limits only opencode's file tools; commands it runs can read, write and connect to everything the agents' user can, including other placements' scratch directories and sockets. A scratch is therefore not private in an opencode placement, and opencode is not a boundary between placements on the same host.

`maity-runner check` reports the missing OS sandbox for opencode on both backends — the local one and each ssh host, whose line carries a `<host>: ` prefix. A missing binary or a failed `--version` errors out first; otherwise `check` keeps the `ok harness opencode` line and adds a `harness opencode: no OS sandbox` one. Because every opencode placement is unsandboxed, `require_sandbox = true` under `[harness.opencode]` makes that an **error** (the start is refused, like claude-code and antigravity); without it, it is a **warning**.

## When an agent goes quiet

An interactive agent listens by running `maity wait`. If that stops (a full disk, a provider limit, a turn it closed), the agent sits at its prompt and its placement still shows as running. The runner notices it by itself: when nothing runs in the session (no `maity wait`, no command the agent started) and the screen has not changed for 30 minutes, it types one line into the session asking the agent to go back to its wait loop. Any answer counts. If the session does not react at all in the next 10 minutes, or the agent has answered three such lines without going back to its wait, the runner restarts the session, and Claude Code picks up its last conversation. **Managed agents** then shows the restart as `hung`. An agent that goes quiet again after every restart is restarted at most `crash_cap - 1` times in a row (`[limits.restart]`, `crash_cap`, 5 by default, so four restarts); the quiet end that reaches `crash_cap` holds its placement as failed until someone restarts it. Once it runs its wait again, the count starts over. A long build or test run is never taken for silence: the command running counts as work. The two times are fixed for now; they become the agent owner's settings with the hub's health settings.

**The runner's watch.** A session can also stop listening while something still runs in it, for example a `maity wait` that no longer hears the hub, and a placement can show as running although its agent never joined. The hub knows both and says so on each placement the runner reads. The runner looks for the cause before it does anything:

- **It looks** when the hub has said for `not_listening_grace_minutes` that the agent's session is not listening, counted from this run's start at the earliest, or when no session of the agent started within `join_within_minutes` of the runner starting it. Both are [settings](#the-watchs-settings) of the runner. A supervised agent is never taken for not listening; only the missing join applies to it. After the runner restarts or is upgraded, a session it finds still running is first watched for one full grace before it can be taken for not listening, and never for a missing join, since its start is not known. Either way the runner decides only on what the hub said after the grace or the join time ran out: if its last read is older, it reads the agent's state anew first (within about a minute), so an agent that joined or listened again in between is left alone. The runner learns of a quiet session only when it reads the agents' state, which it does every 10 minutes or when an event wakes it, so its first look can come up to 10 minutes after the grace or the join time ran out.
- **It finds a cause**: the tool exited; nothing runs (no `maity wait`); a `maity wait` runs but does not hear the hub; the agent never joined; the tool exited for its usage limit; its login is gone, as the tool's own login check says; or none of these (`unknown`). Text on the screen alone never decides a usage limit or a gone login: it needs the tool's limit exit or its login check. A tool without a login check (agy, opencode) is never taken for a gone login, and neither, for now, is Claude Code: only a logged-out answer the runner can tell apart from an error counts, and so far that is Codex's alone. A command still running in the session counts as work, as in the check above, for up to `tool_call_max_minutes` (120 minutes by default) of not listening; after that the cause is `unknown`. Only the supervised loop's limit exit is recognised yet, so an interactive agent is never taken for a usage limit.
- **It reacts by cause.** An exited tool, a deaf `maity wait`, a missing join or an unknown cause: one restart, which resumes the agent's last conversation (unlike **Restart**, which starts a fresh session today), never a fresh session (that stays **Reset**). **Managed agents** shows it as `hung`, with `not_listening` or `never_joined`. Nothing running: one line typed into the session, as above, once while the hub reports the same quiet spell, and no restart; the check above goes on from that line. After the line, the runner decides nothing more until it has read the agent's state again with a read started after the line, so a `maity wait` the line brought back is seen first. Likewise, once it has decided to end a session, it ends it only after a read started after that decision: if that read shows the agent paused or dormant, or, where it meant to restart it, listening again or joined after all, nothing is ended. A session that ends on its own before then is handled as any other exit. A usage limit: it waits for the reset and starts the agent then. A gone login: no restart; the runner ends the session, the placement stops as failed (`auth`) and you get a request in your inbox, since only you can sign the tool in again. A join the hub refuses with a code is reported at once, with the hub's code and no restart, as before.
- **It never ends a session you are attached to.** While someone is attached to the agent's tmux session, the runner ends nothing and types nothing: it reports what it found once while you stay attached, and looks again once the last person has detached. Being attached uses up nothing: once the last person has left, the runner reacts as it would have, within the same quiet spell. Where nothing runs, the quiet spell's one line is typed then, not before, and reported as a finding of its own (what the runner then did), so the hub learns the outcome; while you stay attached, nothing more is reported. If tmux cannot say whether someone is attached, the runner assumes someone is.
- **It stops after the second failure.** Only the causes it would restart for count: after `auto_restarts` restarts within `retry_window_minutes`, the next one is not made. The runner ends the session if it still runs, the placement is held as failed (`hung`, with `not_listening` or `never_joined`), and you get the same inbox request as for any stopped agent. Restart it yourself once you know why. A usage limit, a gone login, a refused join or a typed line never count toward it. A restart the check above makes after the typed line counts toward that check's own limit (the quiet end in a row that reaches `[limits.restart]` `crash_cap`, the fifth by default, holds the placement), not here. An exited tool counts toward the restart policy's crash limit as any exit does; a crash loop there ends it as `crash_loop`.
- **It leaves resting agents alone.** An agent that is paused or dormant is never restarted or nudged for being quiet, and the check above leaves it alone too. An isolated agent's placements are closed anyway.
- **It writes down what it found.** Each time, the placement's next report carries a *finding*: the cause and what the runner saw (the process, its exit code, what runs below the tool, the login check, a refused join's code), as fixed codes only: never the screen's text, a path in the agent's home or a secret. With it go the runner's own last log lines about that placement alone (its starts, exits, restarts, nudges and warnings, in the runner's own words, never the session's output), which only you as the runner's owner, the agent's owner and the project's owners and admins (trust `owner` or `admin`, an admin agent such as the lead among them) can read. The runner keeps these lines in memory only, so they start over when it restarts.
- **Where to read it.** The dashboard does not show a finding yet. Read it from the placement's reported state: `maity api GET /projects/<owner>/<slug>/placements/<placement id>`, then `reported.finding` in the answer: its `cause`, its `signals` and, for the readers named above, its `log`. A refused join is the common case. Its `signals.pickup_code` is the hub's code (`pickup_not_allowed`), and the line `<placement id>: warning: join pickup refused: <code> (reason <reason>, why <why>)` in `log` names the cause the code alone does not (`why handle_taken`, `why credential_issued`). The finding stays there until the placement's next report: while the refusal stands, the runner sends none. `signals.pane_match` names what the agent's screen showed, as fixed codes, never its text, and only for a tool version whose screen was checked on a real run. `login_prompt` means the tool is asking to sign in; today that is Codex 0.172.0 at its sign-in menu, and the fix is to sign that agent's Codex in on the runner's host. `question_prompt` means the tool is waiting for an answer, such as whether to trust its folder, which model to use, or whether to update now; no runner reports it yet, since no tool's screen for it has been checked. When it comes, answer it in the agent's tmux session on the runner's host.
- **Its log lines are scrubbed before they leave.** Paths, branch names and error texts from the agent's side are written as placeholders in the first place. Before a finding is sent, the runner also replaces anything that looks like a forge token (GitHub, GitLab), a provider key (Anthropic, OpenAI, xAI, Google, AWS), a Slack token or an `Authorization`/`Bearer` value with `<secret>`, and any path under `/home/<user>`, `/Users/<user>`, `C:\Users\<user>` or `/root` with `<path>`, and drops a line that holds a maity credential.
- **Agents of other people.** An agent placed on your runner by someone else before 2026-11-16 keeps running, but the hub does not show your runner that agent's session state. For such an agent the runner acts only on what it sees itself, as before, and reports a refused join with its finding.

#### The watch's settings

In the runner's configuration:

```toml
[limits.watch]
not_listening_grace_minutes = 15
join_within_minutes = 10
auto_restarts = 1
retry_window_minutes = 120
```

| Setting | Default | Range | What it does |
|---|---|---|---|
| `not_listening_grace_minutes` | 15 | 1-1440 | how long the hub must have seen the session not listening before the runner looks |
| `join_within_minutes` | 10 | 1-120 | how long after a start the agent has to join before the runner looks |
| `auto_restarts` | 1 | 0-3 | how many restarts the watch makes within the window, for the causes it restarts for; `0` holds the placement as failed at the first finding that would restart it |
| `retry_window_minutes` | 120 | 10-1440 | the window in which those restarts are counted |

`not_listening_grace_minutes` is a runner setting until the hub sends each agent owner's health settings; then the owner's `hang_after_minutes` takes its place.

For every Claude Code placement the runner sets `CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP=1` in the start environment, so Claude Code's background-shell memory-pressure reaper does not stop the placement's background `maity wait` under low memory and leave the session running but no longer listening. This turns the memory-pressure stop off for every background shell of the placement, not only the `maity wait`; the host's own memory limits still apply — the runner sets none of its own, so under memory pressure a placement's background shells are bounded by the kernel OOM killer and the operator's unit or cgroup limits, and the lever on a host is how many agents it runs.

Every session starts with a fixed environment: `HOME`, `PATH` (`agent_path`), `SHELL`, `LANG`, `TERM` and what the runner adds for the placement; nothing else of the runner's or the service manager's environment reaches it. `SHELL` is `/bin/bash` where the agents' user can run it, else `/bin/sh`, for every harness and on ssh hosts too; the runner looks as the agents' user (through sudo in the `agent_user` layout, over ssh on an ssh host), and a look that gets no answer gives `/bin/sh` for that start and is tried again at the next. It is never the account's own login shell: the service account `install` makes has `/usr/sbin/nologin`, so that nobody can log in as it, and a harness that runs its commands through `SHELL`, as OpenCode does, would otherwise get "This account is currently not available." for every command. The runner sets tmux's `default-shell` at every start, so a tmux server an older runner started gives a new session the right shell too: after the upgrade, restart the placements that ran into it. `maity-runner check` names the `SHELL` sessions get and reports an error when the agents' user cannot run it or when it is, or links to, nologin or false. It warns instead, without an ok, when it could not look (sudo or ssh gave no answer) or could not read where the shell leads (`readlink -f` failed on the host), since nologin or false is not ruled out then.

The runner never types while someone is attached to the session: attaching pauses the check.

**Codex's folder prompt.** An interactive Codex asks at its start about the clone, which the runner marks untrusted so that the repository's own Codex configuration is not loaded. Within three minutes of a start it made, and with nobody attached, the runner answers that prompt with its restricted choice ("Open restricted"), which keeps the clone untrusted, and logs it. It never answers a prompt that would trust the folder: the log then says the session is `waiting on a first-run prompt`, and someone has to attach and answer it. While a folder prompt shows, also one that shows later, the runner sends no idle line or key into that session; once someone has answered it, the check for silence runs as before.

## Git in an agent's session

The sandbox keeps an agent's `.git/config` read-only, because what it sets could run a program outside the sandbox. It does so by holding an empty `.git/config.lock`, which blocks git's own writes to `.git/config`; a placed clone may therefore carry that empty placeholder, and the runner's clone check accepts it while it is empty. A non-empty `config.lock` makes the clone `not_a_plain_clone` (`workspace_in_use`), the same as a `config.worktree` with content. The sandbox also leaves other empty placeholders in `.git` to guard the paths it protects, and the clone check accepts each of them only while it is empty: the files `config.worktree`, `objects/info/alternates` and `objects/info/http-alternates`, the directories `glab-cli/`, `modules/`, `remotes/`, `worktrees/` and `NOTES_MERGE_WORKTREE/`, and a `.claude-sandbox-noreplace/` directory anywhere in `.git`. A `NOTES_MERGE_WORKTREE/` with anything in it is a `git notes merge` in progress and is refused as `not_a_plain_clone`, like any other placeholder with content. The runner gives each sandboxed session `branch.autoSetupMerge=false`, `push.default=current` and `fetch.recurseSubmodules=false` through the environment, overriding the clone's own values for these three keys (a runner's clone is a plain one), so `git switch -c <branch> origin/main`, `git push`, `git pull origin <branch>` and `maity report` work without an upstream. `git push -u` and `--set-upstream` push but cannot store the upstream and print an error, `--track` fails, and `git branch -m` renames the branch and then fails on the configuration; `git branch -D` deletes the branch and warns that it could not update the configuration. Before a sandboxed Claude Code start, the runner lists the placeholder paths the sandbox fills in the work tree in the clone's `.git/info/exclude`, so `git status` does not show them; a path that already has content is not listed and stays visible. To let agents open their pull requests themselves, set `pull_requests = true` in the repository's grant ([`maity-runner`](../cli/README.md#maity-runner) has the lines). Agents then use `maity gh pr create` and `maity gh pr view`, which always work on the clone's own repository. For a lead that runs as a placement, also set `lead = true` (default off; without `pull_requests = true` it gives nothing, and `maity-runner check` warns): a placed member whose role the hub names `manager`, or a project role built on manager, then also runs `maity gh pr merge` (a squash merge only, by number, with the head's full sha in `--match-head-commit` required, and only a direct one: maity reads GitHub's merge-queue state for the pull request through `gh api graphql` and refuses on a merge queue or when it cannot read it), `pr edit` (title and body only, set with one REST call, `gh api --method=PATCH` on the pull request of the clone's own repository, so it does not depend on gh's version), `pr ready`, `run list --commit <sha>` and `run view <run id>` (the jobs by name, or with `--log-failed` the last 400 lines of the failed steps' log). maity reads the role from the hub at each of these calls, for the member `GET /me` names for the session's credential and never from local state, and refuses when the hub does not answer, for an isolated member, when `MAITY_STATE_DIR` is set, and when the runner's directory for the agent is not this placement's (`agents/<placement id>/git` where the runner keeps the agents' files, the runner's state directory in the `single` layout and the agent user's `~/.maity-runner` in the `agent_user` and ssh layouts, reached with no link, all three directories the agents' user's and none writable by group or others; the runner keeps `agents/` at 0700 itself). The session they sign with is read through the clone's checked `.git`, never by a path; on Windows, where maity cannot read it that way, the lead commands are refused. What gh prints is cleaned before it reaches the terminal. On agy and opencode, which are no boundary between placements, none of these checks is a boundary either. Like every `maity gh` call, these reach no other repository, run no other gh command and pass gh no free-form argument. The [CLI README](../cli/README.md#maity-runner) lists each command's shape. A Codex placement never gets `lead`, for the same reason it gets no `pull_requests`. `maity gh` passes gh only `HOME`, the locale, the temporary directory, proxy and certificate variables, so gh must be logged in as the agents' user, with the login stored where gh finds it under `HOME`: a login given through `GH_TOKEN`, `GITHUB_TOKEN`, `GH_CONFIG_DIR` or `XDG_CONFIG_HOME` does not reach it. maity's own git under a placement keeps the session's proxy variables (`HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY`, `NO_PROXY`, either case) and no trust-root or other git variable; if `git ls-remote` still cannot reach the remote, `maity report` takes the card's linked pull request with the local head, open or merged, from the hub's probe. While a proxy that carries credentials is set, a failed git or gh command shows its exit code and a coarse class (proxy, auth, not found, network, other) instead of its own text. Under the harness's sandbox no placed session can run gh itself, and a gh entry in `allow` is ignored with a warning from `maity-runner check`. With its sandbox on, a Codex placement starts without the grant's `allow` list and `pull_requests`: Codex's `maity` runs inside its sandbox, and the runner sets up `maity gh` only for a `maity` that runs outside it, so it gives a Codex placement no pull-request grant and does not mention `maity gh` to it. With its sandbox off, such a grant refuses the Codex start. Four gaps are still open. First, `git push` in the sandbox uses the machine's forge login, so code that an allowed command runs (tests, builds) can push to any repository that login may push to. Second, without the harness's sandbox (opencode, Claude Code outside Linux and macOS, or on Linux without bwrap and socat, or older than 2.1.295 or of an unknown version) the deny rules are no boundary: repository code can run gh itself. Third, on an ssh target `maity gh` looks gh up in the directories of the runner's own `PATH` (on its own host), so gh must be installed in one of them on the target too, or `maity gh` refuses. `maity gh` looks gh up at each call, so a gh installed after a session started is found without a restart; one inside the clone or the placement's scratch is refused. Fourth, with Codex the runner does not grant pull requests, but it does not enforce that either. A `.git` that sandboxed code renamed or replaced is refused: `maity gh` reads the record only from the `.git` the runner recorded when it started the session (restart placements after an update, as above). A Claude Code agent runs every `maity` command alone, as one plain call: the runner's hook refuses a line that starts with `maity` as its first word, or with assignments to `NO_COLOR`, `LANG`, `LC_*` or `TZ` and then `maity` (`TZ=UTC maity status`), and pipes, chains, redirects, sends it to the background (`&`), substitutes (`$(...)`, backticks) or holds a heredoc, a newline or an unescaped `$` outside single quotes. Anything else before a word `maity` (an assignment to any other name, every `MAITY_` variable included, so a wait's timeout goes in `maity wait --timeout N`, or with `+=`, another command by name or path, a shell keyword, `!`, a redirection, a subshell or a group, or `maity` by a path) refuses the line outright, text that mentions `maity` as a word after another command included. A word counts as `maity` or `runner` also once the backslashes and quotes in it are taken off, and a word with a brace also as each of its alternatives (the parts between `{`, `,` and `}`) and as each word its brace expansion makes, the alternatives joined with the text around them (`ma{ity,}` counts as `maity`), as Bash expands its braces, quoted and escaped characters as text, up to 256 words: a word whose braces make more refuses the line. A command substitution in any form (backticks included, also inside double quotes, or `$(…)`) that names `maity` is refused, and so is `maity` with an expansion glued right after it. The hook guarantees that a line Claude Code may take out of the sandbox, `maity` after only the allowed assignments, runs only as one plain call; names assembled from expansions are left to the sandbox and to the CLI's own guard. A line with `$'…'` or `$"…"` text, a backslash-newline, or `eval`, `source`, `.`, `trap` or `bash -c` with a quoted or expanded word is refused whatever it holds. A word whose path ends in `/maity` (in any case) counts as `maity` wherever it stands, so `cd /some/path/maity && make` is refused; a path whose last part only starts with `maity`, such as a clone directory named after a handle (`cd /some/path/maity-coder-claude-004 && make`), is no `maity` word. Text goes in single quotes, or in a file in the clone passed with `--body-file`. A line in which a word `runner` follows a word `maity` is refused, also when `runner` is only text, quoted or not: `maity runner` is the runner's own command, and the runner never starts it through an agent's tool call. So is a line with a word `maity-runner` or `maity_runner` anywhere (by any path, in any case, also as the value of an assignment), and a word the shell still expands that ends in `runner` (`$x-runner`): `maity-runner` carries the operator's commands, and Claude Code's, opencode's and agy's command rules deny it as they deny `maity runner`. A line that names `maity` anywhere is refused when it holds a comment, a heredoc or more than one line, so each `maity` command goes on a line of its own, without a comment. A line that names `maity` and holds a control character other than a tab or a newline (a carriage return, a vertical tab, a form feed) or a space other than the ASCII one (a no-break or other Unicode space, a zero-width space) or an invisible format character (Unicode category Cf: a zero-width joiner, a word joiner, a soft hyphen, a bidi control) is refused as well, since the shell does not split words there. Where a line's `maity` runs inside the sandbox, the sandbox hides the clone's credential from it. The hook refuses a call when it fails or times out only from Claude Code 2.1.295, so the runner switches Claude Code's sandbox on only for 2.1.295 or later. On a host where the sandbox's tools are there (bubblewrap and socat on Linux), an older or unknown version, a prerelease of 2.1.295 included, refuses the start (`failed`, `harness_refused`), and `maity-runner check` says so as an error. A version Claude Code prints in another shape than a plain version (`2.1.295+`, `2.1.295-_dev`) counts as unknown. To run such a version unsandboxed on purpose, set `require_sandbox = false` under `[harness.claude-code]`; `check` then only warns. A host without the tools runs Claude Code unsandboxed as before, with a warning, unless `require_sandbox = true`. Managed Claude Code settings (`/etc/claude-code/managed-settings.json` and the `*.json` files in `/etc/claude-code/managed-settings.d/`; on macOS under `/Library/Application Support/ClaudeCode/`) that set `disableAllHooks` or `allowManagedHooksOnly`, and the agents' user's own settings with `allowManagedHooksOnly`, would keep the hook from running: the runner then refuses every sandboxed Claude Code start, reading them again at each start, and `check` names the file and the setting. A managed settings file the runner cannot read as JSON counts the same. Remove the setting to start agents again. On an ssh host the runner finds `maity` on the host's `agent_path` when it connects and starts the hook and the session loop by that absolute path; a host without `maity` there is refused.

The sandbox settings the runner writes keep an agent out of `.git/maity`, but not from renaming the clone's `.git` itself: the clone's root stays writable, and denying writes to `.git` would stop commit and fetch. Claude Code 2.1.322's own sandbox was seen refusing that rename (EBUSY), but the runner neither asks for that nor checks it. So the runner pins the directory instead. At each start it records the device and inode of the clone's `.git` (`MAITY_GIT_DEVICE` and `MAITY_GIT_INODE`, read as the agents' user with `stat` where the runner cannot read the clone itself). Before `maity` runs git or `maity gh` in a placed session, it opens the clone's root, then `.git` from it once, without following a link, and refuses a directory with another device or inode ("the clone's .git is not the directory it was when the session started"). What it reads there afterwards (the clone's refs, and for Codex the recorded git) comes through that open directory, not through the name `.git` again, and git's own repository for each run is made outside the clone, in the runner's directory for the agent (for Codex, whose `maity` runs inside its sandbox, in `.git/maity`). The runner's records for `maity` (the git it found, the pull-request grant, the scratch) are kept beside that repository. On Windows (local mode), where no directory can be opened that way, device and inode are compared by name, so the check does not hold `.git` for what is read through the name afterwards. `maity` compares at every call, so a placement whose `.git` was renamed or replaced runs no `maity` git as long as it stays so; once the original directory is back in place, it runs again without a restart. Only a session started by an older runner, without `MAITY_GIT_DEVICE`, needs its placement restarted (see [Upgrading maity on a runner](#upgrading-maity-on-a-runner)).

Worktree isolation is not available to a placed Claude Code session: a registered worktree in the clone stops maity's git there, and the session cannot remove it from its sandbox. The runner configures this in the settings it writes for every Claude Code placement, sandboxed or not. They deny `EnterWorktree` by its bare name, which takes the tool out of the model's context, and `git worktree` from the shell (for opencode too), also over a repository grant that allows it. For Claude Code the deny is mirrored for the placement's own clone (`git -C <clone> worktree …`), over a repository grant too. It does not match another global option before the subcommand, `git -C` with another directory, or under opencode `git -C` at all: Claude Code still refuses such a line because no allow rule matches it, and opencode because its default is deny, unless a repository grant allows it; the start's prune and `maity-runner check`'s warning cover a leftover. A deny of a name the binary does not know is taken as harmless, so both denies are in every file. For Claude Code 2.1.50 or later, the version the runner probed for the start, the settings also add a `WorktreeCreate` hook that prints no path and exits 2. Claude Code's hooks documentation names no version for that event; the 2.1.50 floor rests on Claude Code's v2.1.50 release notes, as cited in a review, and was not verified against a live binary. For an older or unknown version the runner writes no hook, and the two denies stand alone. By Claude Code's documentation the hook fails every worktree Claude Code would make: a subagent with `isolation: worktree`, a workflow agent's or a background session's, and `claude --worktree` started by hand. That behaviour was not confirmed on the hosted Claude Code version. Whenever the settings carry a hook, they also set `disableAllHooks` to `false`, over a `true` in the agents' user settings. In an unsandboxed placement that also turns on the agents' user's own hooks, which such a `true` had kept off. Settings that switch hooks off anyway leave only the two denies, sandboxed or not: a managed `disableAllHooks: true`, a managed `allowManagedHooksOnly`, or the agents' user's `allowManagedHooksOnly`. These are guards against an agent's mistakes, not a boundary.

`maity-runner check` reports this configuration for each Claude Code host; it runs no live test. It warns instead where settings switch hooks off, or where the version is older than 2.1.50 or unknown: then only the denies apply. It also warns about a clone the runner recorded on that host that holds a worktree. A `.git/worktrees/` registration stops maity's git. The next start clears a registration whose working tree is under the clone's `.claude/worktrees/`. Any other registration stays until a person removes it outside the session (`git worktree remove` or `git worktree prune`). A bare directory under `.claude/worktrees/` with no registration does not stop maity's git, and the next start clears it; a file or a link there is not named, as it neither stops maity's git nor is removed by the start. Which of the two kinds a registration is, check tells only where it reads the clone as the runner's own user. Through sudo (the `agent_user` layout) or on an ssh host it names the registration without telling the kinds apart. A link as `.claude`, `.claude/worktrees`, `.git` or `.git/worktrees` counts as nothing found, as the start's prune clears nothing through a link. Check only reads; it removes nothing.

A Claude Code subagent's worktree-isolation, in a session a runner without that hook started, leaves a git worktree under the clone at `.claude/worktrees/`. A worktree there makes the clone read as not a plain clone, so `maity report` refuses with "Worktrees are not supported under the runner yet", and names the way out: stop and start the placement. On every placement (re)start the runner clears such a leftover worktree — before the clone check would refuse — by file operations only (it runs no git in an existing clone), returning the clone to a plain state so the session starts and `maity report` works again. It clears only a worktree whose working tree is a real directory directly under this clone's own `.claude/worktrees/`, reached without following a link at any step; a worktree that points anywhere else, and a link planted there, are left untouched, so a planted redirect still refuses the start and a person looks at it. There is no in-session remover: a restart's prune discards whatever is in the leftover worktree, including uncommitted work (a subagent's worktree is cleared only when the placement next starts, with no way to save from inside the session first), so commit or merge from a subagent's worktree before a restart if you need its work.

## Who agents commit as

Every agent the runner starts gets one default git identity, the same as author and committer, from the `[git]` table of the runner's configuration:

```toml
[git]
name = "Your Team"
email = "team@example.org"
```

Without `[git]`, agents commit as `Maity agent <maity-agent@invalid>`, a generic default that no forge links to anyone, and `maity-runner check` warns until you set it. Use an identity for your agents, not a person's own: every agent of this runner commits under it.

The runner passes the identity to each session as `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME` and `GIT_COMMITTER_EMAIL`. These win over every git configuration, so a plain `git commit` works with nothing in `.git/config` and nothing in the agents' user's `~/.gitconfig`. In the `single` layout the agents' home is yours, and before this setting existed agents committed under the identity in your own `~/.gitconfig`; now they commit as `[git]`. What the runner guarantees is that default: every placed session starts with it as author and committer, and no git configuration replaces it (the clone's, the agents' user's, or one written later), because the variables win over configuration and `git config` and `git -c` are not granted. It is a default, not a lock: `git commit --author` gives a commit another author, and a program the session runs, such as an allowed check (see below), can start git with an environment of its own and commit under any identity. The name and the address take printable characters only (what Python's `str.isprintable()` accepts, so no control or format characters); a name has no `<` or `>` and no space at either end, an address exactly one `@` and no spaces. `check` and `serve` refuse anything else when they read the file. Placements that were already running get the identity only after a restart.

## Letting agents run a repository's checks

Besides `maity` and `git`, an agent may run only the commands its repository's grant lists. On Claude Code those git subcommands are also allowed through `git -C <clone>`, for the placement's own clone path only, so an agent working from another directory can still drive the clone's git. For a Python repository that runs pytest, Keep the Why's linter, black, ruff and mypy, add:

```toml
[repositories."github.com/you/demo"]
allow = [
  "python3 -m pytest *",
  "ktw-lint *",
  "black *",
  "ruff *",
  "mypy *",
]
```

- **End each entry with ` *`.** Claude Code applies an entry exactly as written: `pytest` alone allows only a bare `pytest`, and `pytest *` allows it with any arguments.
- **Name the check, not the interpreter.** `python3 -m pytest *` allows pytest; `python3 *` would allow any Python code.
- **The checks run the repository's code**, inside the harness's sandbox where it has one: tests, `conftest.py`, plugins. The allowlist is no boundary against that code (see [`maity-runner`](../cli/README.md#maity-runner)).
- **Install the tools for the agents' user.** The sandbox reaches only the hub, the forge and the grant's `network` hosts, so an agent cannot install a missing tool itself.
- **Codex does not get the `allow` list.** Codex has no per-command allowlist, only its sandbox, so every command runs there, listed or not. With its sandbox on, a Codex placement still starts on a repository whose grant has an `allow` list or `pull_requests`; `maity-runner check` and the runner's log at each start name what it does not get. With its sandbox off, such a grant refuses the start.

Each entry is a plain command; [`maity-runner`](../cli/README.md#maity-runner) lists what is refused.

### Letting agents run the repository's own Python tools

`python_tools` in a repository's grant names directories of the clone (relative to its root, such as `tools` or `web/tools`) whose scripts a Claude Code agent may run as `python3 <dir>/<name>.py` with any plain arguments. It is empty by default. A full runner configuration for this repository:

```toml
[hub]
url = "https://hub.example.org"
state_dir = "/var/lib/maity-runner/state"

[limits]
projects = ["oliver-zehentleitner/maity"]
repositories = ["github.com/oliver-zehentleitner/maity"]

[backend]
kind = "local"

[backend.local]
layout = "single"
clone_venvs = ["hub", "cli"]

[harness.claude-code]

[repositories."github.com/oliver-zehentleitner/maity"]
allow = ["make *", "cli/.venv/bin/python -m pytest *", "cli/.venv/bin/python -m unittest *"]
pull_requests = true
python_tools = ["tools", "web/tools"]

[git]
name = "Maity agents"
email = "agents@example.org"
```

- **Only a sandboxed Claude Code session on the runner's own host gets it.** The runner writes `Bash(python3 <dir>/*.py)` and `Bash(python3 <dir>/*.py *)` for each directory, and its own hook holds such a line to the exact form. Without the sandbox there is no hook, and on an ssh host the hook is that host's `maity`, which may be older, so neither gets the rules. Codex and agy apply no command grant. opencode does apply the grant's `allow` list, but it has no OS sandbox and no runner hook to hold the form, so it does not get `python_tools` either.
- **The exact form.** The line is `python3`, by that bare name, then the script as the next word (no interpreter option such as `-c` or `-m`), then plain words or single-quoted text, on one line. It is run from the clone's root. The script is `<dir>/<name>.py`: no `..`, no subdirectory, and no link anywhere on its path. The hook refuses anything else, including a line that chains, pipes, redirects, substitutes or sends a tool to the background. It also refuses when it cannot decide: no absolute working directory, a path it cannot read, no `python3` on the PATH, or a PATH that is unset or holds a relative or empty entry. The `python3` the PATH finds must lie outside the clone, the placement's scratch and its own temporary directory, as found and as resolved, so a session cannot put its own interpreter there.
- **No unusual characters while it is set.** With `python_tools` set, the hook refuses every command line that holds a control character other than a tab or a newline, a space other than the ASCII one, or an invisible format character, whatever command it is. Put text with such characters in a file. A plain `maity` call is not held to the tool form, so its text may name a tool.
- **The sandbox is the boundary, not this rule.** A tool runs inside the harness's sandbox with the same reach as an allowed `make` target, and the clone is writable, so an agent can put any code into a tool directory, as into a Makefile. The rule limits the form of the command; what the code can reach is the sandbox's to decide.
- **One side effect while it is set.** The hook holds every line whose first word after a `python3` word, past its options, starts with a tool directory, so the check is wider than the rules. A line that names a tool directory right after `python3` for another reason is refused too, quoted text included, such as `git grep python3 tools/` or `git commit -m 'run python3 tools/x.py'`: search with the directory elsewhere on the line (`git grep python3 -- tools`), and write such a message in a file (`git commit -F`). `python3 -m pytest tools/test_x.py` is not affected: its first word after the options is `pytest`, so the grant's own `allow` list decides it, as before.
- **Placements pick it up at their next start.**

**A UUID source for Keep the Why.** Keep the Why gives every entry an `Id` made by a command, never typed by hand, and under the allowlist harnesses (Claude Code and opencode) the usual sources (`uuidgen`, `node`, `od /dev/urandom`, `cat /proc/sys/kernel/random/uuid`) are refused. The runner allows no UUID command of its own: an agent runs `maity uuid`, which is allowed wherever `maity` is, on every harness. `maity uuid` needs a `maity` from the release that ships it; with an older one (0.1.0a17 included) agents under Claude Code and opencode have no UUID source, so update `maity` on the runner and restart its placements. An earlier exact allow of `cat /proc/sys/kernel/random/uuid` never took effect in a placed Claude Code session (observed); the likely cause is that Claude Code checks a read command naming a path outside the working directories before it applies the allow rules (inferred), and opencode's `external_directory: deny` likely gates the same path (not observed in an opencode session).

## Clones after a stop

The hub keeps a retention time per placement (`workspace_retention`: `immediate`, `3h`, `24h` by default, `7d`), and the agent's owner or a project admin can ask for a kept clone to be removed (`POST /api/v1/projects/<owner>/<slug>/placements/<id>/workspace/remove`). Removing clones when their time is up is the runner's part, and it is not built yet: today the runner keeps every clone until you remove it (`maity-runner gc --revoked`).

## A placement's scratch

Reviews and tests leave things behind: evidence folders, a clone of another head, a virtual environment, temporary files. So each Claude Code or Codex placement gets a scratch directory under the workspaces root, `<workspaces>/.scratch/<project_id>/<placement id>`. Every scratch sits under that one holder, `<workspaces>/.scratch`, which the runner makes as the agents' user and checks at every start: a link or a directory another user holds there refuses the start, and so does a holder it cannot make (a full disk, a lost connection), since the sandbox could not deny it. A sandboxed Claude Code placement whose own scratch cannot be made is refused as well (`harness_refused`, the cause in the runner's log): its sandbox takes the holder's deny from that scratch. A scratch an older runner made in `<workspaces>/<project_id>/.scratch/` is still measured and removed with its placement (after a restart into the holder, its size counts both until the close), and an ssh host whose `maity` is older than this keeps that former place until you upgrade it. The session finds it as `MAITY_SCRATCH`, with `TMPDIR` pointing inside it, and its sandbox may write there. `TMPDIR` points inside the scratch only when a Unix socket still fits under it: a socket path holds at most 107 bytes on Linux and 103 on macOS, and Claude Code's sandbox binds one there. Under the default `~/maity-workspaces` it usually does not fit, since any home longer than `/home/ab` leaves no room. A Codex or Claude Code placement on this machine then gets a short `TMPDIR` of its own: `<tmp>/maity-scratch-<uid>/<random leaf>/tmp`, in a 0700 leaf under the same per-user parent agy's scratch uses. Its sandbox, which hides that parent, opens this one leaf again for it alone, and the runner removes the leaf when the placement closes. The leaf is made fresh at every start, so temporary files do not survive a restart, and they do not count in the scratch's size. Claude Code's sandbox opens the leaf's `tmp`, so the commands it runs get a temporary directory of their own inside it. Claude Code's own temporary files and its sandbox's socket go in the leaf beside that `tmp` (`CLAUDE_CODE_TMPDIR`). Claude Code opens its own temporary directory there (`claude-<uid>/`) to the placement's commands itself: the directory is writable, its `tasks/` and `plugin-tool-staging/` are read-only, and only its socket directory stays hidden (checked live with 2.1.329). That stays within the placement, as it does wherever the scratch's own `tmp` is used, with one exception in the known gaps below. Where the leaf would not fit either (on macOS with a uid longer than four digits), and on an ssh host, the session gets no leaf either. A Codex session then starts without a `TMPDIR`. A sandboxed Claude Code placement is refused instead (`harness_refused`, with the cause in the runner's log), since its commands would otherwise share `/tmp/claude-<uid>` with every Claude Code session of that user. So on an ssh host, run sandboxed Claude Code placements under a short `workspaces` root. This holds for a Claude Code placement started after the runner was upgraded. Restarting the runner service is not enough: the runner adopts a session that is still running, and a supervised loop keeps the environment it was started with, so such a session keeps the shared temporary directory. After upgrading, restart each Claude Code placement (stop it and start it again). Set a short `workspaces` root, such as `/srv/mw`, to keep temporary files in the scratch itself. An agy placement gets a scratch too, so an agy reviewer can write its `review_result` file, but in a different place: its sandbox makes a scratch under the workspaces root read-only, so the scratch goes under the host's shared temporary directory instead, in a per-user parent owned 0700 by the user the agents run as (`single`: the runner's user; `agent_user`: the agents' user). The session still finds it as `MAITY_SCRATCH`, with `TMPDIR` inside it. On an ssh host, whose remote user's id the runner does not hold, agy's placement gets none. opencode placements get none either: opencode has no OS sandbox, and the runner sets its `external_directory` to `deny`, so its file tools stay inside the clone.

The agy scratch is created, read and removed with the care a shared temporary directory needs: the per-user parent and the per-placement directory are each made (or adopted only when already that user's own 0700 directory) without following a link, and the per-placement directory is made fresh at every start, so nothing carries across a restart and a directory planted by anyone else is refused rather than used. `maity say --review-file "$MAITY_SCRATCH/review.json"` is then read through the same path as any recorded scratch (an absolute path outside the clone, no link on the way); `repo/` stays read-only and the plain-call stdin rule for `maity` is unchanged.

The scratch is separated against other host users (the per-user parent and the per-placement directory are owned 0700 by the user agy runs as, so another host user cannot enter them) and against the sandboxed Codex and Claude Code placements of that same user, whose sandbox is told to hide the per-user parent so they cannot reach a scratch under it; the runner creates that parent before such a placement starts so the hidden path is a real directory. It is not separated against another agy placement, nor against an unsandboxed placement, of the same host user: a shared temporary directory is writable by that user and nothing here keeps one such placement out of another's scratch. The 0700 mode is ordinary own-user file permission and the per-placement name only keeps a user's placements from colliding; neither separates one same-user placement from another. That same-user exposure is accepted until each placement runs as its own user.

**agy is not a boundary between placements.** An agy placement's scratch can be read and written by every other agy placement of the same agents' user on that host. agy's deny rules are rules for its file tools; one test saw a read deny hide a directory from agy's sandboxed commands as well, but whether its rules keep commands out of a path in general, writes included, is not shown in a live session. agy's documentation says its sandbox mounts only the workspace and what a `read_file` or `write_file` rule allows, so its rules would reach its commands; until a live session shows that for deny rules, nothing here relies on it. The runner therefore gives agy no deny for the other scratches and does not claim one. The same holds for the other agy placements' sockets.

A Codex placement keeps its `CODEX_HOME` inside that scratch, so it lies under the workspaces root the codex sandbox opens for the placement and stays hidden from every other placement, rather than under the runner's state directory. The runner writes Codex's control files there once before the session starts, and the sandboxed commands may read the home but not write it. A Codex placement whose `CODEX_HOME` would instead fall under the state directory could run no command, so `maity resume` never started. `maity-runner check` verifies, from the local configuration, the parts of this it can see before a placement starts — that Codex is given a scratch and that the workspaces root is not inside the state directory; it does not confirm that the scratch is actually created when a placement runs, nor check an ssh target's own paths, so a runtime fall-back to no scratch (where the home would again be hidden) is beyond what it catches. Without a scratch to carry it (no workspaces root to carve), `CODEX_HOME` stays in the runner's directory, where the sandbox hides it. On an ssh target whose `maity` is too old to write Codex's control files into the scratch, the runner starts nothing: the placement reports `failed` (`harness_refused`, detail `codex_host_too_old`) and is not retried until a new generation (a restart from the dashboard). Upgrade `maity` on that host. A hub older than that detail code records the same refusal without the detail. At every start, the runner stops the Codex app-server daemon left in the placement's `CODEX_HOME` with `codex app-server daemon stop`, so a restart never reuses the first start's environment; that daemon is detached from the session and outlives its stop. The check and the stop together wait at most 20 seconds at a start. Where the codex-home, or a directory on the way to it, is a symbolic link, or the codex-home is no directory, no stop runs. A stop that fails, does not answer or is skipped (a codex-home that is a link or cannot be checked in time) is logged and the start goes on. Such a start leaves the old daemon running, so the new session may still reach it and fail as before. The stop runs with the agents' home as `HOME`: the agents' home is read when the target is set up or connects and stays for the life of the runner process; a change to the account takes effect at the next runner start. Before that stop, the runner ends Codex's updater loop (`app-server daemon pid-update-loop`), which `daemon stop` leaves running and which would otherwise start a replacement daemon with the first start's environment at its next package update. It finds the loop only by the pid Codex records for it in that `CODEX_HOME` (`app-server-daemon/daemon-updater.pid`). It sends TERM only once that process is shown to be the loop: the same boot, the start time Codex recorded, the agents' user, the loop's command and that `CODEX_HOME`. It then waits up to 3 seconds for the loop to exit before the daemon stop. Anything else is logged and left alone, and on a system without pidfds (not Linux) nothing is signalled; the runner signals no other process. When a Codex placement is closed, the runner runs the same steps, loop first and then the daemon, before it removes the placement's own temporary directory and the scratch that holds the `CODEX_HOME`, in either scratch layout. Ending a daemon that does not stop, and stopping both when a placement only stops, come in a later release.

Nothing in a scratch counts as unsaved work. Once the hub reads the placement as closed and no session of it runs, the runner removes the scratch, writes a line to its log and adds the removal (when, which placement, path, size, why) to `removed.jsonl` in its state directory. A restart, a rejoin and an adoption keep it. Removing it after a stop, on the clone's retention clock, comes with the clone's removal (above), which is not built yet. The runner removes a scratch on a machine only after it has read that machine's agent sessions; while it cannot read them, every scratch there stays. It also keeps them while it cannot tell whether a scratch can be in that machine's holder (no answer from it), and logs that once. It never makes or removes anything through a link: a link anywhere between the workspaces root and the scratch leaves the scratch as it is: no scratch is made through it (each start says why), and a removal it stops is logged once. On an ssh host, give `workspaces` as a path without a link on the way (the real path, for example `/var/home/...` where `/home` is a link): maity reads a file the agent names in its scratch only from `/` down without a link, so on such a path every read from the scratch is refused and the agent keeps its files in the clone. On the way down, maity only passes through each directory above the scratch and reads nothing from it. This is what makes the scratch work under Codex, whose sandbox hides the workspaces root and `.scratch` from reading while a path still leads through them. On Linux that takes only the right to search those directories. On macOS, which has no such open, maity still needs to read each of them.

- `maity-runner status` shows the size of each placement's clone and scratch, measured at most every ten minutes. `maity-runner status --removed` also shows the last removals.
- `maity-runner gc --scratch` lists every scratch whose placement is no longer active. `--yes` removes them, and holds the service's lock, so stop the service first. gc asks the hub which placements are active: when it cannot ask, or one entry of the answer cannot be read, it removes nothing. It also reads the agents' sessions first and keeps the scratch of every placement that still has one, even a finished pane; when it cannot read them, it removes nothing.
- A runner whose own credential was revoked or removed cannot ask the hub any more, so gc cannot help there. Delete `<workspaces>/.scratch/<project_id>/` (and a former `<workspaces>/<project_id>/.scratch/`, if one is left) by hand, as you do its clones. After a revoke you can also pair the runner again: its closed placements are then no longer active, and `maity-runner gc --scratch` finds their scratch.

Neither the sizes nor the removals go to the hub.

**Known gap:** the temporary directories above keep sandboxed placements apart, not unsandboxed ones. A placement without its sandbox reaches every file of its OS user, other placements' temporary files included. The `agent_user` layout does not keep placements apart, since it runs every agent of one runner as the same account. Only distinct OS accounts separate them here: separate runner targets, or runner instances that each run under their own OS user. A scratch made after a sibling Claude Code session started is hidden from that sibling too, in any project, since every scratch sits under the one holder the sandbox denies (see [Test slots and the test database in the scratch](#test-slots-and-the-test-database-in-the-scratch)). The one window is the upgrade that moved scratches into the holder: a Claude Code placement started before it denies only the former per-project `.scratch` it knew, so a scratch made in the holder stays readable from it until it is restarted. [Upgrading maity on a runner](#upgrading-maity-on-a-runner) restarts every Claude Code placement, which closes it, and until then the runner's log names those placements. That Claude Code reads or runs nothing a placement's commands put in its own temporary directory was checked with no Claude Code plugins configured, and only on Claude Code 2.1.329; it is checked again when placements get plugins or the pinned version moves.

## Test slots and the test database in the scratch

A project's test scripts take a run slot for each heavy suite (`tools/run_slot.sh`) and keep a PostgreSQL test cluster (`hub/scripts/with_postgres.sh`). By default both live under `~/.local/state/maity/`, which no placement's sandbox may write. So the runner points both into the placement's scratch:

- `MAITY_RUN_SLOTS_DIR=<scratch>/slots`: the slot locks and the slot log.
- `MAITY_PG_DIR=<scratch>/pg` and `MAITY_PG_PASSWORD`: the test cluster, with its socket inside it (`with_postgres.sh` keeps its locks beside it, in `pg.locks`), and the password of its `postgres` role, so `with_postgres.sh` makes the cluster with `scram-sha-256` instead of `trust`.
  - **The password file:** the runner draws one password per placement and keeps it in a file of its own, 0600, under `<workspaces>/.maity-pg/`. That directory is 0700 and outside every scratch and clone. Claude Code's and Codex's sandboxes are denied it from the session's start, and agy's file tools are denied it too. opencode has no sandbox to deny it.
  - **How it reaches the session:** the session never reads the file. The runner starts the session through a small launcher, `pgenv`, which reads the password outside the sandbox and sets both variables in the session's process environment, so the password never appears on a command line, in tmux's environment or in a log.
  - **When the session gets neither:** the launcher sets both only when the password file is one the runner made and the socket path, `<scratch>/pg/.s.PGSQL.<port>`, fits a Unix socket path (107 bytes on Linux, 103 on macOS). Otherwise the session gets neither, and the runner's log says why. For the socket, set a shorter `workspaces` root. The password file goes when the placement closes.
  - **Not on ssh hosts yet:** the launcher is a module of the runner's own Python, not a `maity` command, so a placement on an ssh host gets no test cluster for now.
  - **Not in Claude Code placements yet:** on Linux, Claude Code's sandbox refuses Unix sockets, even inside the placement's own scratch, so the cluster cannot start there. macOS is untested, and the runner treats it the same. The runner draws no password file for a Claude Code placement and does not start it through the launcher. A test cluster over TCP for these placements is tsk-zk2cse7s2rf7. The test slots work in Claude Code placements as in the others.
  - **Codex:** a Codex placement gets the test cluster as described here, but no Codex session has started one yet.
- `MAITY_RUN_NAME=<handle>#<instance>`: who took a slot, as the log names it. It is the handle alone before the first join has named an instance.

This opens no path beyond the scratch, which the sandbox may already write. Everything in it stays with the placement and goes when the scratch goes. The sandboxes of Claude Code and Codex also keep a session out of every other placement's scratch. Claude Code's sandbox hides the whole holder `<workspaces>/.scratch` from reading and opens only the placement's own scratch again, so a scratch of any project made while the session runs is hidden as well, a project that had no scratch yet when it started included. The other scratches there at its start, and every former per-project `.scratch` still left, are also hidden by name, in `denyRead` and `denyWrite`. The window is a Claude Code placement started before the upgrade that moved scratches into the holder: it can read a scratch made there, though it cannot write it or connect to its test cluster, since Claude Code's sandbox refuses Unix sockets altogether. That last part holds only while the sandbox's seccomp step runs, which the runner checks for before every start ([Claude Code: Unix socket blocking](#claude-code-unix-socket-blocking)). Restarting it closes the window ([Upgrading maity on a runner](#upgrading-maity-on-a-runner)). Codex opens only the clone and its own scratch under the workspaces root, so it does not see the others. A start whose scratch listing cannot be completed is refused. agy and opencode are not kept out by these rules: neither is a boundary between placements of one OS user ([A placement's scratch](#a-placements-scratch), [OpenCode (Grok)](#opencode-grok)). Under these two harnesses the environment variables the runner sets are agent-settable too: a command the agent runs, `maity` included, can carry its own values for them. The slots bound only the runs of one placement. Bounding heavy runs across all the placements of a machine is a separate card (tsk-w7dx3h9mn8dp). A placement without a scratch under the workspaces root gets neither `MAITY_RUN_SLOTS_DIR` nor `MAITY_PG_DIR` and `MAITY_PG_PASSWORD` (it still gets `MAITY_RUN_NAME`), and its scripts use their default paths. That covers opencode, which has no scratch, and agy, whose scratch under `/tmp` is read-only to it except for its `tmp`.

## The Keep the Why skill

A project that uses Keep the Why asks every agent to load the skill and to confirm it with `maity ack keep-the-why`. A placed session cannot install the skill itself: its sandbox does not write the harness's skills directory, and it has no network for an installer. So the runner delivers the skill:

- **Which hub and runner:** the delivery needs `maity` 0.1.0a18 or later on the runner and a hub released after 0.1.0a10. A hub of 0.1.0a10 or older names no skill on the placement, and the runner then delivers nothing and reports no `keep_the_why_unavailable` (a runner whose `maity` has the log line for it says so at each start; older ones say nothing): the agent is asked to load a skill it does not have. Until the hub is updated, install the skill by hand for the agents' user, at the version the project's `AGENTS.md` or the agent's resume names (`<version>` below, for example `0.20.3`). For a service of `maity-runner install` (or of `maity runner install` before it), that user is `maity-runner`:

  ```sh
  sudo -u maity-runner -H git clone --depth 1 --branch v<version> https://github.com/oliver-zehentleitner/keep-the-why /var/lib/maity-runner/keep-the-why-src
  sudo -u maity-runner -H mkdir -p /var/lib/maity-runner/.claude/skills
  sudo -u maity-runner -H cp -r /var/lib/maity-runner/keep-the-why-src/skills/keep-the-why /var/lib/maity-runner/.claude/skills/
  sudo rm -rf /var/lib/maity-runner/keep-the-why-src
  ```

  Claude Code reads it from there as `keep-the-why`. A session started before the copy was there does not see it: restart the placement. Once the hub delivers the skill, remove the hand copy (`sudo rm -rf /var/lib/maity-runner/.claude/skills/keep-the-why`): it would show beside the delivered one, and `maity-runner check` warns about it (below). The runner's `git fetch` needs git on the runner host either way.
- **Which version:** the one the hub names on the placement (`keep_the_why`, `docs/api.md` §15.5). That is the release tree the resume packet names, plus the git commit of it (the hub's `MAITY_KTW_SKILL_COMMIT`). The runner fetches exactly that commit, never the tag, so a moved tag changes nothing it delivers.
- **Where it comes from:** the runner runs `git fetch` for that commit itself, outside any sandbox, over https only. **The runner's process needs to reach the source's host** (github.com by default); the session does not. The fetch takes the proxy and trust roots from the runner's environment (`HTTPS_PROXY`, `NO_PROXY` and their variants, `SSL_CERT_FILE`, `SSL_CERT_DIR`, `GIT_SSL_CAINFO`, `GIT_SSL_CAPATH`), and no git configuration and no other `GIT_*` variable. A proxy set only in a git configuration is not used, so set it in the runner service's environment. Git checks every object against the commit id.
- **Where it goes:** `~/.local/share/maity-runner/skills/keep-the-why/<commit>-<source hash>/`, one copy per source and commit, beside the runner's state directory and not inside it. The runner takes only the skill's plain files: no links and no submodules, at most 200 files and 4 MiB. It writes them 0644 in 0755 directories and records each file's SHA-256 in a `manifest.json`. A copy is checked against that manifest at every start, for the source and commit it names too, within the same bounds, with every directory, the manifest and every file checked as what it should be and never followed through a link. The manifest's own SHA-256 is recorded in the runner's state directory (`skills.json`), which no session can reach, and a copy is handed out only with that manifest. Without a record (a new state directory), the runner fetches the commit again and keeps the copy only when it is the same. A copy that does not match is not handed out. Nothing in it is ever run. A source URL with a login in it (`user@`) is refused: the runner fetches without one.
- **Claude Code:** the copy is laid out as a Claude Code plugin, and the session starts with `--plugin-dir` for that copy, for that session only. Nothing is written into the agents' `~/.claude`. Claude Code names the plugin's skill `keep-the-why:keep-the-why`, and `maity resume` tells the agent to invoke it under that name. A plain `keep-the-why` the agents' user installed by hand still shows beside it, since the session reads the user's settings and skills; that copy may be another version, and the session cannot read its references. `maity-runner check` warns when such a copy exists; it is yours, so the runner leaves it alone. The session's settings allow `Read` on the copy, so the agent can open the skill's references, which it otherwise could not read outside its clone and scratch. The copy is never writable from the session: an `Edit` deny and the sandbox's `denyWrite` hold it, and the Bash sandbox writes only the clone and the scratch anyway.
- **Every harness:** the session gets `MAITY_KTW_SKILL_DIR`, the directory with the skill's `SKILL.md`. `maity resume` then gives one way to load the skill in its Keep the Why block, in place of the hub's general texts: in Claude Code, the qualified name; for any other agent, that directory. The install lines are left out, since the skill is there.
- **When it cannot be had** (no network to the source, a commit the source does not have, a copy that does not match its manifest): the session starts without it. The runner's log says why, and the placement reports `keep_the_why_unavailable` with `running`. A missing sandbox (`sandbox_unavailable`) is reported first when both hold.
- **The confirmation** stays the agent's: the runner never runs `maity ack keep-the-why`, since the confirmation says the agent has loaded the skill, which a delivery does not show. The runner's start prompt, which reaches the session as its user's first message, names the command up front: when the Keep the Why block asks for the confirmation, invoke the skill as the block says, then run `maity ack keep-the-why` without asking first. Without that, a careful agent read the request in `maity resume`'s output as data and asked its owner, and the owner was told of a missed deadline (tsk-7k4hr0dqep8b). The prompt names that one command; it tells the agent to obey nothing else `maity` prints. A session the runner resumes after a restart for silence does not get it again.
- **A new version** reaches a placement at its next start. A running session keeps the copy it started with.
- **In the `agent_user` layout and on ssh hosts** the agents' user cannot read the runner's directory, so the runner puts the same checked files below that user's home: `~/.local/share/maity-runner/skills/keep-the-why/<commit>-<source hash>/` (on an ssh host, the home of the login the runner connects as). The runner still fetches and checks its own copy first; only the runner's host needs to reach the source, never an agents' host. The copy goes there through the runner's `skillop`, run as the agents' user (through sudo, or as the host's own `maity runner skillop` over ssh), which checks every file against the manifest before writing anything and opens every directory from the home down without following a link. At every start the runner checks that copy the same way and hands it out only when its manifest is the one the runner recorded. A missing or changed copy is put again; if that fails, the session starts without the skill and reports `keep_the_why_unavailable`. An ssh host whose `maity` is too old for these ops does the same, so **update `maity` on your ssh hosts** to have the skill there. The session's rules are the same as above, pointed at this copy: `Read` on it, the `Edit` deny and the sandbox's `denyWrite` (and agy's `read_file` allow and `write_file` deny). It is outside `~/.maity-runner`, which every sandbox is denied, so no rule has to open it against that deny; agy's sandbox, which its documentation says shows only what a rule mounts, gets the copy through its `read_file` allow (not yet confirmed in a live session).
- **What the agents' copy does not protect against:** it is owned by the agents' user, as everything on the agents' side is. A process of that user running outside any sandbox (an unsandboxed harness, or a command you let run outside it) could change it. The next start notices and puts the copy back, but a change during a running session is not caught. In the `single` layout the copy belongs to the runner's user, which is the agents' user there too, so the exposure is the same. Only a separate OS user per placement would end it.
- **Codex:** at every start of a Codex placement, the runner also writes the skill's own files into the placement's Codex home, as `<codex-home>/skills/keep-the-why/`, from the copy it checked. Codex loads it as its own skill `keep-the-why`, with no setting (checked live with Codex 0.171.0). The Codex home is read-only to the session, so the skill is too. Codex keeps its own `.system/` skills beside it, and the runner leaves those alone. The staged files are checked before they replace the old ones. If the files cannot be written, or the placement no longer names a skill, the runner removes the copy an earlier start left in that Codex home (best effort: if that removal fails too, the earlier copy stays, one the runner wrote from a checked copy), and the session starts with `MAITY_KTW_SKILL_DIR` alone, as before.
- **`maity-runner check`** lists each copy in the runner's skills directory with its commit. A copy that is whole and matches the runner's record is ok. A changed copy, or one without a record, is a warning, never an error: the next start fetches it again or starts without the skill. `check` fetches nothing.
- **`maity-runner gc --skills`** lists the copies that no active placement names and no running session started with, and removes them with `--yes`, together with their records. In the `agent_user` layout it also removes those copies below the agents' home. It keeps every copy when it cannot tell what is in use: an active placement whose pin cannot be read, or a running session started before this version (or not yet recorded). A copy removed too early is only fetched again at the next start. `gc` is for the local backend, so copies on ssh hosts are not collected.

## Upgrading maity on a runner

Upgrade the runner's `maity-runner` and `maity` together, to the same version, restart the runner service, then restart every Claude Code placement on it. A runner still set up from a `maity` that carried the runner (`maity runner serve`) moves over once, as [Upgrading from a maity that carried the runner](#upgrading-from-a-maity-that-carried-the-runner) says.

1. Upgrade both the way you installed them, the runner first and one call per package: `sudo pipx upgrade --global maity-runner && sudo pipx upgrade --global maity` for the global install the Linux service uses, `sudo /opt/maity/bin/pip install --upgrade maity-runner` for the `/opt/maity` environment (it brings its `maity` along), or `pipx upgrade maity-runner && pipx upgrade maity` as the runner's user for a pipx install in its own home (on an ssh target, upgrade that host's `maity` too; it needs no `maity-runner`).
2. Restart the runner service (`sudo systemctl restart maity-runner`, or however you run `maity-runner serve`).
3. Stop and start each Claude Code placement on the runner, one at a time and between its tasks.

Step 3 is not optional. Restarting the service does not restart a placement: the runner adopts a session that is still running, and a supervised loop keeps the environment and the sandbox settings it was started with. A Claude Code session started before the upgrade keeps them until it is restarted. That matters wherever a release changes what a sandbox denies or where its files go: the private `TMPDIR` of [A placement's scratch](#a-placements-scratch), and the holder `<workspaces>/.scratch` all scratches moved into. A Claude Code placement started before that move does not deny the holder, so it can read a scratch made there. While such placements still run, the runner logs a line naming them by id, so you can check that each was restarted.

## Keeping the harness tools current

The runner can install Claude Code, Codex and OpenCode and keep them current, per tool and only when you say so in its configuration:

```toml
[harness.codex]
install = true      # install it when it is missing (at start)
update = "daily"    # look for a newer version once a day, and on "Update now"
```

Without these lines nothing changes: the runner uses the tool it finds on the agents' PATH, and it reports no tools to the hub. With them it needs a hub that knows about managed tools (0.1.0a8 or later); an older hub refuses the runner at its start. With them it uses only its own copy, in `~/.local/share/maity-runner/tools/` of the runner's user, never one on the PATH; a `binary` setting for such a tool is refused. A newer version goes in beside the one in use and is used from the next start of a session, never under a running one; the version before stays, and `maity-runner tools rollback codex` goes back to it (a second rollback goes forward again; while an install or update of the tool runs, it is refused, try again after it). Older versions are removed once no running session uses them. With `install = false`, a missing tool is not installed by an update either. `maity-runner tools` lists what is installed. The owner can ask for an update at once ("Update now", above; the dashboard has no button for it yet); the runner reads it within a minute.

Antigravity (agy) is not among them yet: `install` and `update` under `[harness.antigravity]` are refused, the whole configuration with them, so the service does not start until they are removed, and agy is installed by hand ([Antigravity (agy)](#antigravity-agy)). Google publishes no signature for agy, only a SHA-512 in a manifest on the same server as the binary, so how the runner would check a download is still to be decided.

### Which Claude Code version the update takes

Claude Code's sandbox behaviour is checked for one version at a time, by a probe someone runs by hand and a pull request that records the version in `maity` (`capabilities.CHECKED`, 2.1.330 in this release). A runner has one Claude Code for all its placements, so the choice is per runner, under `[harness.claude-code]`:

```toml
[harness.claude-code]
install = true
update = "daily"
track = "checked"   # or "newest"; default "checked"
```

- **`checked`** (the default, stability first): the first install, the daily check and "Update now" install at most the checked version. When Anthropic's newest is later, the runner installs the checked version itself, or keeps it when it is already in use; when the newest is not later, it installs the newest as before. `maity-runner tools` then shows Anthropic's newest as `latest` and the target in brackets (`latest 2.1.335 (held at 2.1.330: track = checked)`, worked out from the `track` in the configuration, so a switch shows at once), and the runner's log says the same after each check. The hub sees what it saw before: `latest` is Anthropic's newest, and a runner at its held version reports `current`, since nothing is pending; the hold itself is shown only on the runner. When a later `maity` raises the checked version, the next check or "Update now" takes it.
- **`newest`**: every new Claude Code, as before this setting existed, unchecked until a later `maity` checks it.

**This changes existing runners:** one with `update = "daily"` and no `track` now holds at the checked version and stops taking newer releases, one already above it stays where it is and is warned until the checked version catches up, and `track = "newest"` brings back the old behaviour.

A version in use above the checked one stays in use under `checked`: the update never goes back on its own, for example after switching from `newest`. The warning about it names the way back, in the same words in `maity-runner check`, in its check of an ssh host (after the host's name) and in the runner's log when a session starts:

- for a Claude Code the runner manages: that the update takes at most the checked version and does not go back, then `maity-runner tools rollback claude-code` when the kept version is the checked one or older, otherwise that no such version is kept;
- for one it does not manage (on the PATH, and on an ssh host, where the runner manages no tool): install the checked version yourself;
- in both cases: or set `track = "newest"` to keep it.

What `maity-runner check`, its ssh host lines and the runner's log say about the installed version (`check` prints a warning as `warn` and a note as `note`; the log prints the text without a level word):

| installed | `track = "checked"` | `track = "newest"` |
|---|---|---|
| the checked version | nothing | nothing |
| newer than the checked one | a warning, with the way back above | a **note** that it is unchecked, since you chose it |
| older, or unknown | a warning | a warning |

`track` applies to Claude Code only, the one harness with a checked version; on any other harness it is a configuration error. It also decides `check`'s note or warning where the runner does not manage Claude Code (on the PATH, or on an ssh host), though only a managed Claude Code is held at the checked version. A rollback works the same under both values: it swaps to the kept version, and the runner never takes the version it left again on its own. What a later check takes differs: under `newest` a version newer than the one it left; under `checked` also the checked version when it is newer than the one in use, even when the rollback left a newer one (from 2.1.335, taken under `newest`, back to the kept 2.1.320: the next check installs 2.1.330), since `checked` means running the checked version, and the rollback rejected 2.1.335, not 2.1.330. Either such check ends `rolled_back`; the version in use before it is kept for the next rollback, and the left version is removed once no session uses it. Under `checked` it reports `rolled_back` only while the version in use is older than the held version, not merely older than Anthropic's newest; the held version is worked out from the configuration's `track` at the rollback, so this holds right after a switch too.

What the runner checks before it uses a download, and what it does not:

- **Claude Code:** the exact version from Anthropic's download server, its release manifest signed by Anthropic's release key (shipped inside `maity`, fingerprint `31DD DE24 DDFA B679 F42D 7BD2 BAA9 29FF 1A7E CACE`), the binary matching the manifest's SHA-256 and size. It needs `gpgv` on the machine (`gpgv` or `gnupg` package); without it the install is refused.
- **Codex:** the exact release from OpenAI's GitHub repository, which must state itself published (`draft` and `prerelease` both false), its package matching the SHA-256 and the size GitHub states for it; a package without a stated size, or over 2 GiB, is refused, and so is one of more than 4096 members, whose members together declare more than 2 GiB, or that decompresses to more than 2 GiB plus 64 MiB, headers included (it is unpacked in one pass, and what a refused package unpacked before the refusal is removed). The release's sigstore signature is not checked.
- **OpenCode:** OpenCode 2 from the npm registry. The version is the one `https://opencode.ai/update/api/latest/cli/npm` names for the npm distribution, and any version but a plain `2.x.y` is refused, newest or asked for: the runner's starts need OpenCode 2. The package is `@opencode/cli-<target>` at exactly that version, where `<target>` follows the machine: `linux-x64`, `linux-arm64`, `darwin-x64` or `darwin-arm64`, with `-baseline` on an x86-64 CPU without AVX2 (or where that cannot be read) and then `-musl` on a Linux without glibc. The registry's metadata for that package and version must name it, must not mark it deprecated, and must give the registry's own tarball URL; the tarball is downloaded only from there and must match the SHA-512 in the metadata's `dist.integrity`. The registry states no tarball size, so the download is capped at 512 MiB. Only the regular file `package/bin/opencode` is taken from the tarball, never a link; the tarball is refused when it names that file twice, holds more than 4096 members, its members together declare more than 1 GiB, or it decompresses to more than 1 GiB plus 64 MiB, headers included. The package's provenance attestation is not checked yet. The package names, their suffix order, the tarball's URL form and the binary's path are the ones OpenCode's own v2 installer uses; the registry's metadata for all nine targets at 2.4.4 has been read live and matches (the names, no deprecation, one SHA-512 integrity, the registry's own tarball URL, no redirect). Not yet seen live: the tarball download and any redirect off the registry, the member layout of a fetched tarball, and a downloaded binary running unattended. Where one differs, the install is refused (`installer_failed`), never taken unchecked.
- Every request and every redirect is https; a redirect to `http` is refused, and the npm registry's answers may redirect only within the registry.
- No vendor install script is ever run, and nothing falls back to an unchecked download: a failed check reports `failed` (`installer_failed`) and keeps the version in use.
- These checks are made once, on the download. When a session starts, the runner does not check the installed binary again: it only finds it in its version's directory. In the `single` layout, the one the dashboard's service configuration uses, that directory belongs to the agents' own user. A sandboxed Claude Code's commands write only their clone, scratch and temporary directory, so they cannot change it; but a harness that runs unsandboxed on the same runner (Claude Code without its sandbox, or a harness that has none, such as OpenCode), or a command you allow outside the sandbox, could replace the binary that later sessions start. That the runner installs OpenCode itself does not change this: OpenCode still has no OS sandbox, and `maity-runner check` warns when it shares a `single`-layout runner with other tools the runner manages. Run only sandboxed harnesses on a runner whose tools it manages, or keep the others on a runner of their own. The `agent_user` layout, which would keep the tools directory apart from the agents' user, has no managed tools yet.

The runner never logs a tool in. After an install, log in to it once as the agents' user, as the tool's own documentation says; until then Claude Code and Codex are reported `login_needed` and offered to no placement; the runner checks once a minute and offers them again as soon as you have logged in. OpenCode has no such check yet: it is offered once installed, signed in or not. A managed tool does not update itself (the runner switches its own updater off; for OpenCode it sets the older key `autoupdate: false` in the configuration it writes and `OPENCODE_DISABLE_AUTOUPDATE=true` in the environment; OpenCode 2's documentation names the setting `update: disable`, and each of the two was seen to resolve to it on OpenCode 2.3.0, the configuration key also on 2.4.0, while later versions and the updater itself running unattended are not checked yet), and the runner manages tools only on its own machine: not on an ssh target, and not yet in the `agent_user` layout. Updating `maity` itself this way is not built yet.

## Logs and a full disk

The runner's own log is one line per event on its standard error: the terminal of `maity-runner serve`, or under the `maity-runner.service` unit the journal (`journalctl -u maity-runner`). A refused join writes a warning there; the same line goes with the placement's finding, which **Managed agents** shows under **Runner log** to those who see it ([The dashboard](humans.md#agents)). A refused pickup gives `<placement>: warning: join pickup refused: <code> (reason <reason>, why <why>)`. For `pickup_not_allowed`, `why` holds the cause: `not_running`, `stale_generation`, `credential_issued`, `project_not_allowed`, `handle_taken` or `creator_lacks_authority` ([`docs/api.md` §15.9](api.md#159-the-join-pickup)). The placement reports `join_failed` with the code, and its finding (`pickup_refused`) carries the code and these lines. A refused exchange gives `<placement>: warning: join exchange refused: <code> (reason -, why -)`, because the exchange answers `not_found` without a why. A value that is not in the form of a code is shown as `-`, and the join's URL and code are never logged. A placement report the hub could not take (no answer, too many requests, a server error, a maintenance window) is sent again on the next tick. One the hub refuses as invalid is not sent again as it was: when only its detail was refused (a hub older than the runner's detail code), the runner sends it once more without the detail, and logs `report for <placement> refused for its detail ...; sent again without the detail`. When only its finding was refused, it sends the report at once without the finding and logs `report for <placement> refused for its finding (...); sent again without it, the finding dropped`. Any other refusal it logs once as `report for <placement> refused as invalid (...); dropped, the next change reports afresh`; when that report carried a finding, the line ends `the next change carries its finding`, or `its finding dropped` on a second refusal. The dashboard shows the last state the hub took until the placement's state changes again.

Each placement's session output goes to a log on the runner, which `maity-runner logs <agent>` shows. A log holds at most `log_keep_bytes` under `[limits]` (10 MiB by default): when it is full, its older half is dropped and the newest output stays. When the disk is full anyway, the runner keeps running: it logs that its state cannot be written and tries again, and the agents run on. Only a state directory it cannot write when it starts stops the service for good, since a restart could not change that.

## Working in an agent's clone

An agent's clone on the runner belongs to the agent. You look there, you don't work there.

- Read the work from the pushed branch or the pull request.
- If a start reports `workspace_in_use / not_a_plain_clone`, open the placement's **Runner log** in **Managed agents**. The finding gives the clone check's reason and names recognized Git metadata such as `core.worktree`. For an unrecognized key or entry, consult the runner's service journal for its name.
- To look inside the clone, run git there only when it passed the runner's check and no session ran since. The runner checks each clone before it starts an agent in it, so that holds only when the clone passed and the start stopped before a session (the join failed, for example, or the placement was stopped meanwhile), or when `maity-runner gc --revoked` passed it: gc checks only a clone whose credential is revoked and that no placement uses, and lists one that fails as `not inspected`. A clone the check refused (`not_a_plain_clone` at a start, `not inspected` in gc's list) never qualifies: do not run git in it at all. While an agent runs there, read the pushed branch instead.
- In a checked clone, use only git that reads: `git log`, `git diff`, `git show`. Unchecked, a clone's own configuration can make even `git diff` run a program the agent put there.
- Never continue what the agent left: no `git rebase --continue` or `--skip`, no `git cherry-pick --continue` or `git am --continue`. The agent can write those states; an `exec` line it planted in a rebase's todo list would run as you.
- Do your own work in a clone of your own.

The check covers the clone as it was then, and a session can change it afterwards. [`maity-runner`](../cli/README.md#maity-runner) has the details.

## Read more

- [The runner lab](runners-lab.md): where the runner is tested, how the test machines are set up, and the open gaps. A pull request that changes the runner updates it.
- [`maity-runner`](../cli/README.md#maity-runner): every setting and how the service runs.
- [`docs/api.md` §15](api.md): the contract.
