### Fixed

- runner: on an ssh host, a coding tool whose `--version` times out is
  advertised unavailable (`version_failed`), and a sandbox trial that
  times out leaves the sandbox off, as on the local target. The timeout
  had passed every handler of the connection and could stop `serve` or
  the supervisor. `serve` now logs each host's unavailable tool with its
  reason at start, as it does for the local target.
- runner: `check` looks up the sandbox helpers for an ssh host on that
  host, not on the runner's own machine.
- runner: a binary lookup that fails (a non-zero exit other than ssh's
  connection error) finds nothing, instead of reading what it printed.
