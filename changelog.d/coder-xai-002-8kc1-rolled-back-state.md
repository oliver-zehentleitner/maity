### Fixed

- cli: the runner's tool check no longer reports `rolled_back` for a version
  that failed its version answer. Such a version is kept in `skipped` as before
  and also marked in `failed` in the tool's `state.json` (empty in a file from
  before, and dropped by a runner from before): a later check that finds it
  again still reports `failed` with `version_failed`, and only a version a
  rollback left reports `rolled_back` (tsk-8kc15abe8rzm).
