### Fixed

- cli: the runner does the scratch part of a closed placement's close once when only the push
  key's part of it has to wait. Since a close also ends the push key's agent (#2819, #2822),
  every tick repeated all of it while that part waited: on a runner whose first look at the agents' files had failed (a start writing there
  at that moment is enough), for up to a minute, with or without a push key configured. What
  showed was a `scratch left on <target>` or `TMPDIR left on <target>` line at every tick
  for a scratch that is a link, and the removals tried again each time. Now the rest of the
  close is done in one pass and each later tick asks the push part alone. While a start of
  the closed placement is still in flight the whole close comes again as before, so a scratch
  that start makes late is removed (tsk-h4fjmkhd0ghs).
- cli: the push key test for a start decided in a tick
  (`test_a_start_decided_in_a_tick_keeps_that_tick_from_ending_the_placements_former_agent`)
  holds the first start's key back until the tick's look at the agents is over, and runs in
  both states that look can leave, the target read and the target unread. It asked for an
  empty `push_retry` while the tick's listing of the agents' files ran beside the start's
  writes, and failed once in CI when the listing met a file as it was renamed. Tests only
  (tsk-h4fjmkhd0ghs).
