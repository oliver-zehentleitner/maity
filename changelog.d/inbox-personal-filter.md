### Added

- hub: `GET /requests` takes two optional filters (docs/api.md §7): `personal`
  (`true` only personal requests, `false` only the others) and
  `project=<owner>/<slug>` (only that project's requests, by its current name
  or an old one). They combine with `status`, the other filters and paging,
  and are applied in the database, so pages stay full. A `project` that is no
  `<owner>/<slug>` is `invalid`; one that names no project lists nothing,
  and a bad cursor or other bad value is refused alike whatever it names.
  A NUL in `class`, `asked_by` or `to`, which PostgreSQL cannot bind and
  answered 500 on this route, is `invalid` (`control_character`).
  Without them the list is as before (tsk-zvhhdv1z8w3k).

### Fixed

- web: a project's inbox no longer reads the whole cross-project inbox to
  show the open personal requests about the project: it asks
  `GET /requests?personal=true` (an outsider's tab adds `project=`), which
  costs the hub the same however many projects the human is in. The
  @-mention picker of a request reuses the member list the view read already
  instead of reading it at each opening (tsk-zvhhdv1z8w3k).
