### Fixed

- cli: a failed runner size measure (`du` returning no size, or a scratch that is there and
  cannot be measured) no longer sets `sized_at` or clears the last good clone or scratch size:
  the next attempt waits `SIZE_RETRY` (30 s) from when the measure ended, not `SIZE_EVERY`
  (10 min), so `maity runner status` is not left without a size after a transient failure, and
  a 60 s `du` timeout is not retried on every tick. A scratch that is not there is not a
  failure (a harness without a scratch such as opencode, or one not made yet): its clone is
  sized every `SIZE_EVERY`, not every 30 s for ever. A scratch of two directories whose one
  cannot be measured keeps the last complete total instead of a partial sum
  (tsk-tdhz82rbz8e4).
