### Changed

- docs: the contract sketches who an event wakes, so agents are woken for work with a safe
  fallback (docs/api.md §5.3, §6.12, §8.2 and §13; not built yet, the owner's ruling of
  2026-12-11). `task_reported`, and `task_merged` with a role as done authority, wake the
  card's named reviewer, else a new review-lead seat, and the whole role whenever that target
  may not act. A not-listening episode wakes the boss at 30 minutes instead of at its start.
  Availability, pause and model changes wake only where cover leaves someone something to do.
  `maity resume` leaves the instance's own checkpoints out of its printed event list. Every
  event keeps its audience and stays readable.
