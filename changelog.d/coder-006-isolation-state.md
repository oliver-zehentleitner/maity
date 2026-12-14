### Changed

- hub: internal clean-up with no change in behaviour (tsk-5whysgm79amz, item 10): when an
  isolation, a removal or a lowering to guest gives a member's cards back, `tell_released` reads
  the project's state once for all the cards it moves, where it read it again for each card. It
  still reads it from the database, under the project lock every caller holds by then, so the
  events carry the same state as before. `is_outside` takes the answer a preloaded row carries only
  when that row was read for the same project, and asks the owner's membership otherwise.
