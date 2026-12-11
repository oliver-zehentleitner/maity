### Changed

- docs: the `maity wait` row of docs/api.md §13 and the long-poll paragraph of `GET …/events`
  name `--related`: what it returns and reads past, that what it reads past is acknowledged at
  the hub and misses the next `maity resume`, and that it is refused with `--keep-cursor`, so a
  supervised session cannot use it (tsk-hy6qq9zdep93).
