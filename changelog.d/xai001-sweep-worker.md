### Changed

- hub: the seventeen background workers that claim a pass per interval share one loop,
  `worker_runs.SweepWorker`; each keeps its interval, claim name, thread name, stop and join,
  failure log line, and whether it waits out a maintenance window or hands its stop event to the
  pass. No behaviour change (tsk-dzpzpn5xrm5j).
