### Fixed

- tools: `tools/run_slot.sh` no longer drops a run's start line from the slot log when several
  runs start at once while the log is being created; the run that saw no log and then the log
  another run had just created skipped its line (tsk-a8m3617j0nks).
