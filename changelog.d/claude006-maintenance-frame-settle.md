### Fixed

- hub: the test fixture also waits for a running `maintenance-frame` read
  in each test's teardown (`settle_frame_reads`), so a frame read that
  outlives its test, or never ends, fails the test that started it
  rather than the next one; single-test regression tests cover a late
  success, a late failure and a stuck read (tsk-a9cds5kynax6).
