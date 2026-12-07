### Fixed

- hub, tests: the two tests of a migration that deadlocks with a hub
  transaction on PostgreSQL make the migration the side that is rolled
  back, in every run. Before, the hub's statement was let go once the
  migration waited, and when that took longer than PostgreSQL's
  `deadlock_timeout` (1 s) on a loaded runner, the hub's session found
  the cycle and lost instead. Now the migration's wait is the one that
  closes the cycle and the hub's session does not look for one; the
  tests also assert that the one retry logged was for a deadlock. The
  retry itself is unchanged (tsk-ayhxy28bcnap).
