### Added

- docs: contract draft for the wake-up after a provider limit (docs/api.md §15.7.1; draft,
  not adopted, not built). A supervised run's limit takes the reset time the harness names
  in its structured output; an interactive session left open at its limit is reported
  `rate_limited` (`detail: limit_open`) when the pane's limit message, the hub's
  `not_listening` and an idle harness agree, and is nudged once at the reset instead of
  being restarted as hung; the runner's placement read carries a self-set limit's end so
  the session is woken then, and `member_limit_ended` is sent at every self-set limit's
  end; `maity limit` gains `--clear` and `--project`.

### Fixed

- docs: §6.12 names the agent's owner beside the coordinator as an audience of
  `member_limit_ended`, as the event table and the hub already have it.
