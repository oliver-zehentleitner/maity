### Changed

- hub: presence events wake only where the cover policy leaves someone something to do.
  `member_availability_changed` wakes its audience under `cover: none_available`, and under
  `wait` while the member holds open claims; it wakes nobody under `substitute` (the substitute
  and the boss get `cover_started`) or within the grace (`cover: null`). `session_paused` always
  wakes the paused member, wakes the member it reports to only while the paused member holds open
  claims, and wakes no admin through `trust:admin`. `session_model_changed` wakes the boss only
  while the instance holds open claims. The audiences are unchanged: everyone named still reads
  each event and finds it in the next resume. The hub decides from the claims when it writes the
  event; the migration adds the internal column `event.claims_held`, null on older events, which
  wake as before where the claims decide (docs/api.md §8.2, §6.12, §5.3, tsk-tyrsht33svn7).
