### Fixed

- runner: a Keep the Why skill copy the runner holds no record of (a state directory made anew,
  the skills directory kept) is replaced by the fresh fetch when its manifest differs, instead
  of reporting `keep_the_why_unavailable` until it was removed by hand. The old copy is renamed
  aside and the new one renamed into place, the old one put back when that fails (on Windows a
  copy with an open file is left as it was and the start goes on without the skill); a runner
  stopped in between leaves only a `.fetch-` directory, which the next start does not need and
  `gc --skills` removes. A recorded copy is still never fetched for or replaced, and neither is
  a copy a running session started with, since a session reads it by path while it runs
  (tsk-xn6m7cx4ft16).

### Changed

- runner: the Keep the Why plugin's description names the package, "delivered by maity-runner",
  for copies fetched from now on; copies the runner already recorded keep the former text
  (tsk-xn6m7cx4ft16, tsk-p955hzehqdkk).
