### Added

- hub: a placement that keeps restarting is flagged (docs/api.md §15.14, "Flapping"). Six
  restarts within an hour set `health.flapping: true` and `health.flapping_since`, served to
  humans and agents, and `flapping` to the runner. A restart is a start the runner reports
  after an exit (the step in a report's `restarts`), except one after `network`, or a
  `POST …/restart`. Starts after a provider limit and after `updated` count. A restart or a
  change of the spec by a human, or by an agent with trust `admin` or `owner`, clears the
  flag, as does a human's `go` on an agent's proposed change. The clearing restart is the first
  of a new window. Starts the runner reported coalesced count without the exit they followed.
  The refusals (`placement_flapping`), the event and the owner's request come later, and the
  runner does not honour the flag yet. A migration adds `placement_restart` and
  `placement.flapping_since`.
