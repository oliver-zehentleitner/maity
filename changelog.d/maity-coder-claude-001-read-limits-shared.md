### Fixed

- hub: a limit counted in two fixed windows (the reads per credential, the shared limits on
  PostgreSQL, the registration breaker) is compared exactly, in whole clock ticks: a request
  that exactly fits is no longer refused at some moments (a float compare put 20 more after
  60 at 20 s into the minute at 60.00000000000001 of 60), and every excess, however small, is
  refused. One rule, `shared_counts.fits`, decides for all of them (tsk-a62a06pakm2m).

### Changed

- hub: the read limit's refusal is built by `errors.rate_limited`, which takes a message; its
  answer is byte for byte what it was ("too many reads for this credential"), and the instance's
  `max_reads_per_minute` is read through `limits.of` behind the same 30 s cache
  (tsk-a62a06pakm2m).
