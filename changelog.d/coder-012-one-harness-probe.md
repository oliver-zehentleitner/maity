### Changed

- runner: the local target and an ssh host probe a coding tool with one
  copy of each step: finding the binaries, reading `--version`, the
  sandbox trial, and which tool's sandbox is on or held back for its
  version. What is advertised and logged is unchanged on both. How each
  host kind runs a step stays its own: the timeouts, the `PATH` given,
  the runner's home as the working directory here, the cached trial here,
  and an ssh host's timeout that is not caught.
- runner: `check` and the probes look up a binary as the agents' user
  with the same one-call lookup an ssh host uses.
