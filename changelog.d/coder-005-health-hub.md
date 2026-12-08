### Added

- hub: a runner's status report takes `last_activity_at`, `run` and `nudge` (docs/api.md §15.7).
  `last_activity_at` is clamped like `since` and stored in `reported`; `run` (`open`, `waiting`) is
  stored in `reported`, only with `state: running` (`run: only_with_running`) and only for a
  supervised placement (`run: only_supervised`); the hub opens no run yet, `open_run` comes with
  usage (§15.15). A `nudge` outcome is checked and, with no nudge issued yet, ignored.
  `last_activity_at` is `null` or text in the RFC 3339 form (date, `T`, time, `Z` or an offset),
  checked before it is read as a time, so neither a number nor a string such as `"42"` passes;
  `run` and `nudge` are a value or absent, never `null`. A `running` report that changes only
  `last_activity_at` moves `reported`, keeps its `since`, and writes no `placement_reported` event
  (§15.14). Its `since` is compared as the runner sent it, kept beside the clamped one and never
  served, so the hub's clamp in either direction neither hides a state entered again nor makes
  one; any other state takes the whole path.
- hub: placements carry `health` and `nudge` (§15.14): to humans and agents `health` is
  `{state: "ok", asked_at, reply_by, flapping: false, flapping_since, settings}`, to the runner
  `{flapping: false, settings}`; `settings` are the contract's defaults (30, 10 and 120 minutes),
  and `nudge` is `null`. A runner that sees `health` on its placements sends `run` and
  `last_activity_at`. Check-ins, nudges, flapping and the owner's and a profile's own settings
  are later work. The fixture hub's placements, the seeded ones and the new ones, carry the same.
