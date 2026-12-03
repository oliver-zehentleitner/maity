### Fixed

- hub: the test fixture also waits for a running `maintenance-frame` read
  in each test's teardown (`settle_frame_reads`, up to 15 s), so a frame
  read lands in the test that started it rather than the next one; a read
  that ends within the wait is accepted, and only a read still alive
  after it fails that test. Single-test regression tests cover a late
  success, a late failure, a stuck read and the deadline shared by two
  reads (tsk-a9cds5kynax6).
