### Fixed

- hub: the held-read tests of the claim requests (a request filed or
  settled, the reader's trust making or unmaking a confirmer, the
  substitute starting to stand in) make their change once the read
  holds: after its opening answer and its loop's first look, not after
  a fixed 0.6 s. On a loaded machine the opening answer came later than
  that and read the change itself, so nothing moved afterwards and the
  read ran to its deadline, as it should; the test then failed with "it
  answered at its deadline". The bounds keep their 5 s and 8 s and run
  from the change. The reads wait 55 s and the change is made within
  30 s of their start, so a deadline answer comes 25 s or more after
  the change and a wake the hub misses fails the bound, which is also
  as long as a test waits for its read. No hub code changes
  (tsk-4f2kqtmx0842).
