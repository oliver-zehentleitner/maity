### Changed

- web: at pairing the dashboard proposes a complete runner.toml (tsk-9s7wtctmpc67): `[git]`
  from the git identity of one's own agents in the chosen projects (chosen in a list, or left a
  comment), a grant with `pull_requests = true` per repository, the tools one picks (Claude
  Code, Codex, Antigravity) with their models, `install = true` and `update = "daily"` on the
  service way for the tools the runner has an installer for, `max_agents = 4`, and install's
  paths on the service way. It holds no secret and is text only, copied by hand: the hub
  neither stores nor sends it. Repositories are named as the runner names them, once each, and
  one whose URL is no host/owner/name is left out instead of making the runner refuse the file.
- web: one's own runner's card on the Runners page offers, under **Proposed configuration**,
  settings to merge into the runner's existing file, never a replacement: no `[hub]` or
  `[backend]`, no command that writes the file, and what the runner reports it restricts kept
  (`require_local_approval = true`, `max_agents`, its projects and repositories, each tool's
  modes, default mode, models, efforts, install and update), with the tools it advertises
  picked. A reported tool's `install` and `update` are written exactly as reported,
  `install = false` and `update = "never"` too, so a merge over a file with them on does not
  keep them on; a tool the runner does not report gets neither. It never has an active key that could allow more than the runner reports:
  `pull_requests = true` is an opt-in comment in each grant, and before the runner reports, its
  projects, repositories and each tool's modes and models are comments that suggest the hub's.
  A tool that reports no models gets none, not the `opus` and `sonnet` proposed at pairing. A report without
  `require_local_approval` leaves it to the file in a comment, as no report does.
- web: the service way's start step says the runner installs the tools picked that it can
  install, not Claude Code alone.
- web: the service way's login step names the tools picked there, each with the line that
  shows the version the runner installed and the line that starts it to log in (agy signs in
  when it is run); at pairing the terminal way starts from the tools picked on the service way.
- web: the service's hint no longer says `install = true` works for Claude Code and Codex
  only, or that agy has to be installed first; the runner installs OpenCode and agy too. A
  service proposal with agy gets `install = true` and `update = "daily"` and a comment that agy
  is an unsigned download, needs a CPU with PCLMULQDQ and updates itself; a card keeps agy's install and update as the
  runner reports them, with that comment where it installs agy, one that it only updates an agy
  it installed earlier (each update an unsigned download that needs a CPU with PCLMULQDQ, and
  agy updating itself) for `install = false` with daily
  updates, and none where it does neither.
- docs/runners.md: the service way shows the complete proposal and says what goes into it, and
  that a paired runner's card proposes settings to merge.

### Added

- cli: a test reads every configuration the dashboard can propose with the runner's own
  configuration reader (skipped without node).
