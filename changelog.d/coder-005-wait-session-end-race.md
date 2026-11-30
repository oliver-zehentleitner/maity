### Fixed

- hub: a `GET /me/notifications` wait whose session ends while it starts answers `401`,
  not `200`: the session record it answers on is read in the snapshot that found the
  session live, so the record of that session's own end can no longer answer it.
