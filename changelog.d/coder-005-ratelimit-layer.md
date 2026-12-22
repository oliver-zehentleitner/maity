### Changed

- hub: the counts with no limit of their own and the "shut for a minute" breakers have one
  layer in `ratelimit` (`Counter`, `Breaker`), on the same backends as `Limiter` (shared on
  PostgreSQL, else in the process). The registration breaker and its dropped-requests count,
  the device-code breaker and the wrong codes of a second-factor session use it; `Limiter.take`
  is built on `place`, and `blocked` on the same trim and wait as a hit. Every limit, window,
  key, refusal (status, code, message, `Retry-After`) and side effect stays as it was
  (tsk-5sfts81hr516, part 1 of 2).

### Fixed

- hub: two wrong codes of one second-factor session checked at the same moment in one process
  both count now; the count in the process had no lock and could lose one, so a session could
  get more than its five tries (§2.8.2, tsk-5sfts81hr516).
