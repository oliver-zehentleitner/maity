### Fixed

- cli: the push key test for a start decided in a tick
  (`test_a_start_decided_in_a_tick_keeps_that_tick_from_ending_the_placements_former_agent`)
  holds the first start's key back until the tick's look at the agents is over, and runs in
  both states that look can leave, the target read and the target unread. It asked for an
  empty `push_retry` while the tick's listing of the agents' files ran beside the start's
  writes, and failed once in CI when the listing met a file as it was renamed. Tests only; the
  runner is unchanged (tsk-h4fjmkhd0ghs).
