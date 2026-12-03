### Added

- cli: the runner installs and updates OpenCode like Claude Code and Codex
  (`install = true`, `update = "daily"` under `[harness.opencode]`): the exact
  release from GitHub, checked against the SHA-256 GitHub's release API states
  for its package, beside the version in use, with rollback, in
  `maity-runner tools` and in the tools the runner reports. A managed OpenCode
  does not update itself. agy is still installed by hand.

### Changed

- cli: `maity-runner check` warns when opencode shares a `single`-layout
  runner with other tools the runner manages, since its agents could replace
  their binaries.
