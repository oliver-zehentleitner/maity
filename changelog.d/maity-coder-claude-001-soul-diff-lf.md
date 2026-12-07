### Fixed

- hub: the diff in a soul notice (`soul_change.diff`) ends a line at LF alone,
  as `diff -u` does: a soul with an embedded U+2028, U+2029, CR or another
  Unicode line boundary no longer shows a false `\ No newline at end of file`
  marker or wrong hunk line counts.
