### Changed

- hub: a held `GET …/events?wait=N` is no longer woken by an event written on the same
  replica whose audience cannot concern it, and reads once at its deadline instead, so a
  long-poll wait costs fewer database reads while unrelated events happen. What it
  delivers and its cursor are unchanged.
