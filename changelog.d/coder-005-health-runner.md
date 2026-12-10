### Added

- cli: the runner's supervised loop passes the harness's output on to the session as it
  comes and keeps a record of its runs, and the runner reports `run` and
  `last_activity_at` to a hub whose placements carry `health` (docs/api.md §15.14). A
  short wait between two runs still reaches the hub as a new run. The output itself is
  never read; ending a run whose tool call stays open past `tool_call_max_minutes` comes
  with the first harness whose tool events are verified.
