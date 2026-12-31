### Changed

- docs: `docs/api.md` §15.13 proposes, not built yet (tsk-3tzhegcrr48h), how a
  start finds a local-mode run that outlived a crashed local mode on Linux and
  macOS: a run lock only the harness inherits, a run record published before
  the blocked harness may run, a takeover only with the run lock free and no
  live run recorded, the refusal `harness_running` with a stop command on Linux
  and macOS only for a run whose recorded leader is still there,
  and `run_unpublished` when the record cannot be published. The proposal is
  with the contract arbiter.
- docs: §15.13 and `cli/context/runner.md` say a copy lost its `retry-of` mark
  when it was first started at its path, not when it arrived there, so a
  hand-made `.replaced-*` of a copy not yet started there still carries the
  mark (notes on tsk-3tzhegcrr48h from the review of #1294).
