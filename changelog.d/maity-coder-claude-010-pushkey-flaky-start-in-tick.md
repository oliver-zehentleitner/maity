### Fixed

- cli: two runner tests that each failed once in CI no longer leave open which comes first,
  the tick's first look at the agents' files or the start's writes there: the push key test
  for a start decided in a tick
  (`test_a_start_decided_in_a_tick_keeps_that_tick_from_ending_the_placements_former_agent`,
  now in both states that look can leave, the target read and the target unread) and
  `test_a_scratch_that_is_a_link_is_neither_made_nor_removed`. Both hold the start's key back
  until the look is over. Two tests pin what the runner does today while the push key's part
  of a close waits: the whole close comes again at each tick, and that is what removes a
  scratch a start in flight makes late. Tests only; the runner is unchanged
  (tsk-h4fjmkhd0ghs).
