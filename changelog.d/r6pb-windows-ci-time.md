### Changed

- ci: the CLI tests' fake hub stops at once instead of after half a second per test (the
  CLI suite on Linux: 912 s before, 300 s after), for `cli-windows`, which took 26 to 28 of
  its 30 minutes; that job now lists its 30 slowest test phases at the end of the log.
