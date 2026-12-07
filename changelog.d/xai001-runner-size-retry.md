### Fixed

- cli: a failed runner size measure (`du` returning no size) no longer sets
  `sized_at` or clears the last good clone or scratch size: the next attempt
  waits `SIZE_RETRY` (30 s), not `SIZE_EVERY` (10 min), so `maity runner status`
  is not left without a size after a transient failure and a 60 s `du` timeout
  is not retried every tick (tsk-tdhz82rbz8e4).
