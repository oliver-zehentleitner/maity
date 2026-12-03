### Fixed

- hub: the remaining wake-skip tests with a 1-second deadline wait 3 s,
  as the ones fixed before did, and no longer fail or pass without their
  final read when a loaded runner makes the first read late. The tests
  of the final read now prove that it ran after the wait's first pause,
  not only that the end of the wait was reached, and they run without
  timed passes, which could read an event in full between its commit and
  its skip and leave no final read to test (tsk-3rx20zxajqg7).
