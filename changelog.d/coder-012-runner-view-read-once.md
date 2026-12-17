### Changed

- hub: a runner view reads the viewer's projects of the runner once and
  uses them for both its `projects` and the viewer's part of
  `capabilities`. A viewer who is not the runner's owner costs two
  statements fewer per runner on `GET /runners` and on a project's runner
  list, and the two parts of one answer can no longer disagree when an
  attachment or membership changes between two reads. The answers are
  otherwise unchanged; the owner's rows cost as before.
