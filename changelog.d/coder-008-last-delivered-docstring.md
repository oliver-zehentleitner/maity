### Fixed

- hub: the `20261210113135_last_delivered` migration's docstring and its Keep the Why entry
  now state the backfill's cost correctly: at most three executemany calls, each one keyed
  `UPDATE` per row, with memory growing with the distinct members, instances and cards
  (tsk-y4dvapb4yte2).
