### Changed

- hub, tests: one statement counter, `tests/statements.py`, for every cost test. It leaves
  out SQLite's `PRAGMA query_only`, which comes with the pooled connection a call gets, not
  with what it reads, so the tests that count with `count_statements` are no longer exposed
  to that flake (only the `Server-Timing` test counts it, as the hub's header does). The
  load tests' own counters and memory peak, and the list-row tests'
  `owner`, project id and keyed-rows helpers, are shared; every bound is unchanged
  (tsk-nx6k6yph7ep3).
