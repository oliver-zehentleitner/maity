### Fixed

- cli: the plain-call hook no longer refuses held, plain `maity` calls whose
  closed quotes hold `#`, `<<` or the other quote character (e.g.
  `'see #12'`, `"it's merged"`); escaped hashes, real comments, prefixed
  lines and `runner` (including behind `--`) stay refused.
