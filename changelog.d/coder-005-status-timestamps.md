### Fixed

- hub: a runner's status report takes `since`, `retry_at` and `deadline_at` only as text in the
  RFC 3339 form (date, `T`, time, `Z` or an offset), as `last_activity_at` already is (docs/api.md
  §1, §15.7). A number is refused `datetime_type`, other text, such as `"42"` (which was read as
  1970-01-01T00:00:42Z) or a date without a time, `format`. `retry_at` and `deadline_at` stay
  optional and take `null`; `since` stays required and is refused `null` as before.
