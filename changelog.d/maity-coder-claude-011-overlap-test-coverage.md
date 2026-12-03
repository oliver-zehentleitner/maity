### Changed

- tools: the tests of `tools/overlap.sh` also run the row refusals (a space
  or an ASCII control byte in a branch name, a row of another shape) in a
  UTF-8 locale whose collation widens a bracket range, such as
  `de_DE.UTF-8`, where one is installed. They cover a backslash in a branch
  name (the row is read as listed, never as an escape or a continued line),
  a fork's row that shares a branch name beyond ASCII with the branch
  (checked, not left out as its own), and a `NOT_IN_NAME` in the caller's
  environment (ignored). `overlap.sh` itself is unchanged
  (tsk-jg7kdgds28q2).

### Fixed

- docs: the context entry on the overlap check counted three bytes of
  `日本/ブランチ` in 0x80 to 0x9f; there are eight (tsk-jg7kdgds28q2).
