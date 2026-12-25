### Changed

- docs: the `maity wait` row of docs/api.md §13 and the long-poll paragraph of `GET …/events`
  name `--related`: what it returns and reads past; that with it or `--kind` the cursor the
  CLI saves moves past a page with nothing wanted at once, which the next call acknowledges at
  the hub, but on a page with events to return only to the last one returned, which the hub
  acknowledges only when a later call carries it (the next `maity wait`, or `maity resume`,
  which sends it); so an event read past before that last one is not listed by `maity resume`
  but can come again to a resume that sends no cursor, and one after it comes again to the next wait and to `maity resume`;
  and that either is refused with `--keep-cursor`, so a supervised session cannot use it
  (tsk-hy6qq9zdep93).
