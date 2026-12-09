### Fixed

- hub: a `closed_after` query of the task list and the overview outside the years 1 to 9999 once
  in UTC, and a project absence's `until` before the year 1 once in UTC
  (`0001-01-01T00:00:00+02:00`), are refused `invalid` with `out_of_range` instead of answering
  500 (docs/api.md §1.1, §6.1, §6.4, §6.11). An absence `until` more than 90 days ahead stays
  `too_far`, the year 9999 end included.
- hub: the ticker's `since` as a date with an offset-like suffix and no time (`2026-10-22Z`,
  `2026-10-22+02:00`, `9999-12-31-02:00`) is refused `invalid` ("since needs an offset"), as a
  `since` without an offset is (§17.9). Such a value was read as a time without a zone: it
  answered 500 when the listing compared it with an item's time.
- hub: an absence `until` without an offset is refused `invalid` with
  `details.fields.absence: "needs_a_zone"`, as `closed_after` is; it answered 500.

### Changed

- hub: the ticker's `since` given as a full timestamp outside the years 1 to 9999 once in UTC
  (`0001-01-01T00:00:00+02:00`) is refused `invalid` with `out_of_range` (§17.9), as the other
  time inputs are. Such a value was taken before, not a 500. A `since` with an offset and
  without seconds (`2026-10-22T10:00Z`) is still taken.
