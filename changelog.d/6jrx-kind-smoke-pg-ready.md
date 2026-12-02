### Fixed

- ci: the chart's kind smoke no longer fails when its first `psql` runs
  while the postgres image restarts after its init. The smoke's
  PostgreSQL is ready only over TCP, and the smoke waits, bounded, until
  `psql` reaches the socket.
