### Added

- cli: the runner's watch ends the first finding of a quiet spell with a diagnostic in
  `finding.log`: its counts, the session's activity, the session's process tree (base names
  and four words, capped) and the last 40 lines of its screen, scrubbed. Where the hub says
  not listening while a process below the harness keeps the watch from acting, the
  diagnostic goes as a finding of its own (`unknown`, nothing ended). Once per quiet spell;
  `[limits.watch] diagnose` and `diagnose_agents` turn it off or limit it to named agents
  (docs/api.md §15.7, docs/runners.md).
