### Changed

- cli: while the hub marks a placement as flapping (`health.flapping`, docs/api.md §15.14),
  the runner starts nothing by itself after an exit: a crash's backoff, a provider limit,
  the end by its own idle check or by the watch and a failed start are reported `exited`
  with their reason and `retry_at: null`, a backoff already pending is cancelled, and so is
  a wait for a free slot after such an exit (reported with the exit's reason and code, not
  `capacity`); the runner logs the hold once. A running agent is left running, and a first
  start (waiting for a slot or not), a start
  after a stop and a new generation start as before; a clearing on the same generation
  starts the agent at the next pass. Comes with the CLI release after 0.1.1; a hub without
  the flag (0.1.3 and earlier) never holds.
