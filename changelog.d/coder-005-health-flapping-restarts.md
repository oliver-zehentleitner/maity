### Fixed

- cli: a start after an exit that first waited for a free slot or for local approval now
  counts in the reported `restarts`, as a direct restart does, so the hub's flapping window
  (docs/api.md §15.14) sees every start after an exit; a first start that waited for a slot
  still reports `restarts: 0`.
