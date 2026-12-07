### Fixed

- hub: the held-read tests of the claim requests (a request filed or
  settled, the reader's trust making or unmaking a confirmer, the
  substitute starting to stand in) make their change once the read
  holds: after its opening answer and its loop's first look, not after
  a fixed 0.6 s. On a loaded machine the opening answer came later than
  that and read the change itself, so nothing moved afterwards and the
  read ran to its deadline, as it should; the test then failed with "it
  answered at its deadline". The bounds keep their 5 s and 8 s and run
  from the change, so a wake the hub misses still fails them. No hub
  code changes (tsk-4f2kqtmx0842).
