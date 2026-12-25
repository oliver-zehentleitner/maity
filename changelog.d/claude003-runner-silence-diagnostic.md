### Added

- cli: the runner's watch ends the first finding of a quiet spell with a diagnostic in
  `finding.log`, in the runner's own facts only: its counts, the session's activity and the
  session's process tree by program name, pid and run time (no argument, no environment, no
  screen line). Where the hub says not listening while a process below the harness keeps the
  watch from acting, the diagnostic goes as a finding of its own (`unknown`, nothing ended).
  Once per quiet spell; `[limits.watch] diagnose` and `diagnose_agents` turn it off or limit
  it to named agents (docs/api.md §15.7, docs/runners.md).
