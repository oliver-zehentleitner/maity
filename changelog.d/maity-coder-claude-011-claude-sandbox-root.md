### Security

- runner: a sandboxed Claude Code session reads only its own clone and its own scratch under
  the workspaces root, and nothing else there: no other agent's clone, whenever it was made.
  The runner's settings deny the whole root for reading and open the clone and the scratch
  again inside it; the clone's own `.git/maity` stays hidden from the commands the session
  runs, and `~/.local/state/maity` in the agents' home is hidden from Claude Code's sandbox
  too. It covers Claude Code's and Codex's sandboxes only: agy, opencode and a Claude Code
  session without its sandbox can read whatever the agents' OS user can. After upgrading,
  restart every Claude Code placement: a session started earlier runs with the read rules it
  was started with, a restart gives it the current ones, and the runner's log names the
  placements on the earlier rules. On a runner that serves more than one project or more
  than one owner: when the runner's log names no placement on the earlier rules any more,
  rejoin every placement. For each, the agent's owner revokes the agent's credential in the
  dashboard, then restarts the placement with `maity placement restart <agent> --rejoin`.
  The runner picks up a new join, and the placement starts with a new session credential.
  See docs/runners.md, "Upgrading maity on a runner".

### Changed

- runner: a sandboxed Claude Code start is refused (`harness_refused`, the cause in the
  runner's log) where the workspaces root cannot be hidden from its sandbox: where the
  agents' home, a directory of `agent_path`, the Claude Code binary, the delivered skill or a
  dev venv lies under the root, or the root is not known for the target. `maity-runner check`
  names it as an error beforehand: from the local configuration and the Claude Code binary it
  found, each path as given and as resolved, and for each ssh host from the remote home, the
  host's `agent_path` and the Claude Code binary found there, or a `binary` configured as a
  path where none was found. A `..` segment in a path is folded before the comparison and two
  leading slashes are taken as one, at a start and in `check`, on an ssh host by the path's
  text alone.
- runner: `maity-runner check` and the runner's log take Claude Code 2.1.336 as the version
  whose sandbox was checked (2.1.330 before), and a runner's own Claude Code update under
  `track = "checked"` installs at most 2.1.336.

### Added

- runner: `cli/tests/claude_sandbox_probe.py` checks the read rules under the workspaces
  root on an installed Claude Code (points 6 and 7), the state directory's deny in both
  orders. Its steps 6a.5, 7.13 and 4.11 start a script in the probe's own clone that tries
  the state directory, the other clones and scratches, and the protected git paths itself,
  so the sandbox answers. Each script run first reads a control file of its own and makes a
  control write in that clone; where one of them does not hold, the step is INCONCLUSIVE and
  never passes. A command that a permission rule refused never counts as the
  sandbox's answer: a step the sandbox must answer is then INCONCLUSIVE, and a step whose
  command line names a protected path passes as the outer layer only and says so. A count
  of 1 or more fails a counting step.
  The probe reads a count from the last line of a result, whatever language the host's
  tools speak, runs a step once more when the model made no tool call, and names a session
  file of another Claude Code session on the host as such instead of failing on it. It takes
  a permission rule's denial of Read or Write in Claude Code 2.1.336's wording as well as in
  the earlier one. It needs
  `pip install -e cli` and `pip install -e cli/runner`.
