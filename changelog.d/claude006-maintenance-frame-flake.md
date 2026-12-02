### Fixed

- hub: the test fixture waits for a `maintenance-frame` read that an
  earlier test's 503 page started before it resets the frame, so the read
  no longer leaks a frame into the next test
  (`test_a_failing_frame_read_is_tried_again_only_after_a_rest` failed on
  MariaDB at #2357; tsk-cpyqh9c2p9cs).
