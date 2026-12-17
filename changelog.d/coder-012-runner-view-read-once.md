### Changed

- hub: a runner view reads the viewer's projects of the runner once and
  uses them for both its `projects` and the viewer's part of
  `capabilities`. For a viewer who is not the runner's owner, a runner
  that has reported its capabilities costs two statements fewer on
  `GET /runners` and on a project's runner list, on SQLite, MariaDB and
  PostgreSQL alike; a runner before its first
  hello, and the owner's rows, cost as before. `projects` and
  `capabilities.projects` now come from the same list, so they can no
  longer disagree within one answer. The answers are otherwise unchanged.
