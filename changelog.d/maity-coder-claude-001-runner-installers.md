### Added

- cli: the runner installs and updates OpenCode like Claude Code and Codex
  (`install = true`, `update = "daily"` under `[harness.opencode]`): OpenCode 2
  from the npm registry, the exact `@opencode/cli-<target>` package checked
  against the SHA-512 integrity the registry states for it, beside the version
  in use, with rollback, in `maity-runner tools` and in the tools the runner
  reports. Any major other than 2 is refused. A managed OpenCode does not
  update itself. agy is still installed by hand.

### Changed

- cli: `maity-runner check` warns when opencode shares a `single`-layout
  runner with other tools the runner manages, since its agents could replace
  their binaries, and names opencode's missing sandbox also before the runner
  has installed it.

### Security

- cli: the runner's tool downloads follow redirects only over https (the npm
  registry's only within the registry), are capped in size, and Codex's is
  taken only from a release stated as published and with a stated size. A
  package archive is read once, in stream mode, and refused past 4096 members,
  past its cap on the members' declared sizes, or once its decompressed bytes,
  headers included, pass that cap plus 64 MiB; a damaged or truncated archive,
  or one whose chained headers exhaust Python's recursion limit,
  is refused as a failed install, and a Claude Code manifest's size is
  refused unless it is a whole number. A download URL or redirect with a user,
  a password, an empty host or a port other than 443 is refused.
