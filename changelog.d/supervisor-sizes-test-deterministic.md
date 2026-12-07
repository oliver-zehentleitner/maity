### Fixed

- cli: the runner's size test (`test_the_clone_and_scratch_sizes_are_measured_for_the_status`)
  joins the start task before its first size is read, and no longer after a join with a 5 s
  limit. A first measure that overlapped the start task's writes in the clone could fail and was
  not repeated for ten minutes, so the record had no size (main CI run 45146363157). Tests only;
  the assertions and the runner are unchanged (tsk-4mt369csr75p).
