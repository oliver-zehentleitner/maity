### Fixed

- web: the board's context entry counts six reads in flight at the board load,
  not five; the closed columns are two reads since #1980.
