### Added

- cli: the runner installs and updates Antigravity (agy) like Claude Code,
  Codex and OpenCode (`install = true`, `update = "daily"` under
  `[harness.antigravity]`), checked the way Google's own installer checks it:
  the manifest for this platform from the vendor's pinned host, the payload
  only from Google's bucket path for the agy CLI (every redirect held to
  that path, every download capped at 512 MiB), its SHA-512 the manifest's,
  and of a tarball only the regular file `antigravity`; beside the version in
  use, with rollback, in `maity-runner tools` and in the tools the runner
  reports. Google signs nothing for agy. agy still updates itself in the
  background; the runner has no switch for that.

### Changed

- cli: `maity-runner check` reports an error on a Linux x86-64 whose CPU lacks
  PCLMULQDQ, which agy needs, and the runner's agy install refuses such a CPU
  before fetching anything; `check` also warns when a managed tool's binary
  answers a version other than the one the runner installed. A tool whose
  install directory cannot be made now ends as `failed` instead of staying
  `installing`.
