### Changed

- hub: a card write recomputes the open release's readiness only when it can change it
  (tsk-j4000xbasxty). Those writes are: the release card itself, a card the release ships, a
  write given `ships_with`, or any write after the project's probe source changed. A title edit
  on an unrelated card no longer reads the release's pull requests and groups. Setting or
  removing a GitLab project token rechecks at once. `release_ready` fires as before. The
  project's open release card is read through one helper, `releases.open_release`.
