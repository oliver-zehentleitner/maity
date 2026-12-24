### Changed

- hub: the hub's tests compare the CLI's copies of the hub's ids, listed values and name
  rules (`maity.approvedhead`, `maity.names`) with the hub's own definitions
  (`hub/tests/test_cli_copies.py`), so a change under `hub/` alone to one of them fails in
  the hub's CI jobs; the CLI's jobs do not run for such a change. Tests only; the CLI's own
  comparisons stay as they are (tsk-mnkb8rrg6a6a).
