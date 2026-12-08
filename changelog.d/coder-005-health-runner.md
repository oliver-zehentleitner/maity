### Added

- cli: the runner's supervised loop reads the harness's output and keeps a record of
  its runs, and reports `run` and `last_activity_at` to a hub whose placements carry
  `health` (docs/api.md §15.14). A run whose tool call stays open past
  `tool_call_max_minutes` is ended and resumed, reported `exited`, `hung`, `tool`,
  and held as `failed` at the crash cap. No harness has a verified tool-event table
  yet, so that backstop is inactive until one is captured.
