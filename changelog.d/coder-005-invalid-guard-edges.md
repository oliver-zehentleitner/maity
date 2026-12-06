### Fixed

- web: `make -C web check`'s check for a written-out invalid/details.fields
  guard no longer counts a comparison that stands only in a comment or a
  string, and tells two errors apart by their whole path (`a.err`,
  `b.err`, `this.err`).
