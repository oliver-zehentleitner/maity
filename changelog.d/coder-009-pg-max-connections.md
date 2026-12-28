### Fixed

- ci: `hub-postgresql` no longer runs out of database connections (`no_slots`, "too many
  clients already"): the job raises its PostgreSQL service's `max_connections` from 100 to 400
  before the tests and checks the value, and the test engine keeps two idle connections instead
  of 16 (the same ceiling of 32). `hub-load` is unchanged.
