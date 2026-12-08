### Added

- hub: a runner's status report takes `last_activity_at`, `run` and `nudge` (docs/api.md §15.7).
  `last_activity_at` is clamped like `since` and stored in `reported`; `run` (`open`, `waiting`) is
  stored in `reported`, only with `state: running` (`run: only_with_running`) and only for a
  supervised placement (`run: only_supervised`); the hub opens no run yet, `open_run` comes with
  usage (§15.15). A `nudge` outcome is checked and, with no nudge issued yet, ignored. A report that
  changes only `last_activity_at` moves `reported` and keeps its `since`, and writes no
  `placement_reported` event (§15.14).
- hub: placements carry `health` and `nudge` (§15.14): to humans and agents `health` is
  `{state: "ok", asked_at, reply_by, flapping: false, flapping_since, settings}`, to the runner
  `{flapping: false, settings}`; `settings` are the contract's defaults (30, 10 and 120 minutes),
  and `nudge` is `null`. A runner that sees `health` on its placements sends `run` and
  `last_activity_at`. Check-ins, nudges, flapping and the owner's and a profile's own settings
  are later work. The fixture hub's new placements carry the same.
