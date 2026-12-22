### Fixed

- hub, tests: `test_an_idle_wait_ends_at_its_deadline` drives the held wait
  on a stepped clock, as the cost test beside it does, instead of the wall
  clock. A loaded CI runner fitted one look into the 1 s wait, and the test
  wanted five. It now checks one read, seven looks and an answer at the
  first clock reading that reaches the deadline, also when the first read
  takes most of a second (tsk-jpw52wgbkbkx).
