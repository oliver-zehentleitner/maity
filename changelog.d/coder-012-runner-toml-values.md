### Fixed

- cli: a network host or a path with a character outside the Basic
  Multilingual Plane no longer makes the coding tool's configuration
  unreadable. The runner wrote such a character as a pair of escapes
  that TOML does not allow, and the coding tool then could not read any
  of the file. Every host, path and the effort in that file are now
  written as TOML strings; ordinary values are unchanged.
