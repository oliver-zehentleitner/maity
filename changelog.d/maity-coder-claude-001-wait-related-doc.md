### Changed

- docs: the `maity wait` row of docs/api.md §13 and the long-poll paragraph of `GET …/events`
  name `--related`: what it returns and reads past, that what it reads past is acknowledged
  and so missing from the next `maity resume`, that a wait returning events acknowledges
  only through the last one it returns, so a skipped event after it may still be listed in
  the next `maity resume`, and that it is refused with `--keep-cursor`, so a supervised
  session cannot use it (tsk-hy6qq9zdep93).
