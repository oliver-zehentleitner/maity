### Changed

- cli: a second `maity-runner serve` on the same state directory, or one started while
  `maity-runner stop-all` or `gc --yes` runs, is refused before it probes a harness, reaches
  an ssh host or builds its supervisor and tools keeper, instead of after all of that. The
  service takes its lock right after the pairing checks, so an unpaired runner still hears to
  run `maity-runner pair` first. The refusal, its text and the exit code 78 are unchanged
  (tsk-zn4bnfwgpst3).
- cli: the tool lock of the runner's managed tools and the service's lock on its state
  directory share one file-lock helper (`maity_runner.filelock`); `serve.hold_lock` is now
  the context manager `serve.one_service`. Every refusal keeps its text and exit code
  (tsk-zn4bnfwgpst3).
