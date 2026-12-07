### Security

- runner: a sandboxed Claude Code session on a runner keeps to its own clone and its own
  scratch; it reads no other agent's clone. After upgrading, restart every Claude Code
  placement: a session started earlier keeps the rules it was started with until it is
  restarted, and the runner's log names those placements. On a runner that serves more than
  one project or more than one owner: when the runner's log names no such placement any more,
  rejoin every placement. For each, the agent's owner revokes the agent's credential in the
  dashboard, then restarts the placement with `maity placement restart <agent> --rejoin`.
  The placement starts with a new session credential. See docs/runners.md, "Upgrading maity
  on a runner".

### Changed

- runner: a sandboxed Claude Code start that cannot be kept to its own clone and scratch is
  refused (`harness_refused`, the cause in the runner's log), and `maity-runner check` names
  it as an error beforehand, for this machine and for each ssh host.
- runner: `maity-runner check` and the runner's log take Claude Code 2.1.336 as the checked
  version (2.1.330 before), and a runner that updates Claude Code itself under
  `track = "checked"` installs 2.1.336.

### Added

- runner: `cli/tests/claude_sandbox_probe.py` checks the runner's sandbox rules on an
  installed Claude Code; it is run by hand on a host and needs `pip install -e cli` and
  `pip install -e cli/runner`.
