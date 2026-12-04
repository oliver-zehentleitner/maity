### Fixed

- hub: the wake-skip tests no longer fail on a loaded runner. A wait's
  deadline counts from before its first read, so the tests whose answer
  comes at the deadline wait 3 s instead of 1 s, and the deadline still
  ends them; the failing final read test starts its event and its
  shutdown only once the wait's first pass has passed its deadline and
  shutdown check and pauses, not as soon as the first read returned
  (tsk-hb2gjcxa25x3).
