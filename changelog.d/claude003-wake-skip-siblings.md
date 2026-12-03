### Fixed

- hub: the remaining wake-skip tests with a 1-second deadline wait 3 s,
  as the ones fixed before did, and no longer fail or pass without their
  final read when a loaded runner makes the first read late. The tests
  of a failing final read and of a reader gone in it prove that the read
  ran after the wait's first pause, and run without timed passes, which
  could read an event in full between its commit and its skip and leave
  no final read to test. The racing-event test counts the final read
  itself, not only the check before it, and requires its event to race
  inside the held wait, before or during that read; its seed skip
  commits before the loop goes on, so it keeps its timed passes
  (tsk-3rx20zxajqg7).
