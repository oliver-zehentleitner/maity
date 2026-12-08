### Fixed

- hub: a timestamp that falls outside the years 1 to 9999 once converted to UTC, such as
  `0001-01-01T00:00:00+02:00` or `9999-12-31T23:59:59-02:00`, is refused `invalid` with
  `out_of_range` for that field instead of answering 500: in a runner's status and workspace
  reports, its targets and tools, `POST /me/limit` and the maintenance window (docs/api.md §1.1).
- hub: a runner's target `unreachable_since`, a tool's `checked_at` and `updated_at`, and the
  workspace report's `removes_at` and `remove_requested_at` take only RFC 3339 text with an
  offset, as the status report's times already do: a number is refused `datetime_type`, other
  text such as `"42"` `format`. `null` and omission stay as they were; every runner release
  sends these times as `YYYY-MM-DDTHH:MM:SSZ`.
- hub: a time before the year 1000 is served with its four-digit year (`0500-06-01T12:00:00Z`);
  it was written as `500-06-01T12:00:00Z` on Linux.
