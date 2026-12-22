### Fixed

- cli: `maity runner <command>` for an operator command that moved to the maity-runner package
  (`pair`, `serve`, `check`, …) names the package on Windows too, and `serve` exits 78 there as
  elsewhere; the Windows refusal had hidden that line and exited 4. The runner's agents'-side
  operations stay refused on Windows.

### Changed

- cli: `maity` and `maity-runner` map an error to its line and exit code through one shared
  module, `maity.exitmap` (`ERRORS`, `failure`, `explain`, `isolated`, `utf8_streams`), instead
  of the runner's copy of maity's mapping that called `maity.cli`'s private helpers.
  `maity.cli._utf8_streams` and `_explain` stay for released runners. No other message or exit
  code changes, pinned for both entry points.
