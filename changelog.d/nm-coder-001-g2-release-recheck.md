### Changed

- hub: a card write recomputes the open release's readiness only when it can change it
  (tsk-j4000xbasxty). Those writes are: the release card itself, a card the release ships, or a
  write given `ships_with`. A title edit on an unrelated card no longer reads the release's
  pull requests, groups and probe state. `release_ready` fires as before. The project's open
  release card is read through one helper, `releases.open_release`.
