### Changed

- cli: Codex's updater check and the supervised loop's reap read `/proc/<pid>/stat` through
  one parse (`maity.runner.procstat.stat_fields`, the fields after the last `)`), with no
  change in what either says for a file the kernel writes (tsk-86z6tacfrvvt).

### Removed

- cli: re-exports nothing read, or only tests: `STOP_TIMEOUT`, `UPDATER_ARGV`, `UPDATER_DIR`
  and `UPDATER_PID` from `maity_runner.codexd` (`maity.runner.codexd` keeps them),
  `maity_runner.watch.WIRE_FORMAT`, and the join's `_state_dir_line`, which only forwarded
  to `state.state_dir_line` (tsk-86z6tacfrvvt).
