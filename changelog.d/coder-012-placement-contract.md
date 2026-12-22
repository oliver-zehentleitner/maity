### Changed

- hub: a project admin who does not own a placement's runner is refused a
  stop, a `workspace_retention` change and a `DELETE` of it with
  `forbidden` and `details.reason: runner_owner_only`, as a change of
  spec, a start and a restart already were; having a held clone removed
  stays open to them.
- hub: a runner owner outside the project gets only the runner owner row:
  their stop and `DELETE` of a placement on their runner answer that row,
  and every other placement route is `not_found` to them.

### Fixed

- docs: the placement contract (docs/api.md §15.6, its index rows and the
  error table) now describes as the code does them the stop on a pending
  proposal, a stop or retention change while a change of spec is open,
  the refusals of a restart, the profile owner's start and a start while a
  consent request is open.
