### Added

- docs: contract for the wake-up after a provider limit (docs/api.md §15.7.1, with pointers
  in §6.12, §8.2, §13, §15.7, §15.8, §15.10 and §15.14; adopted 2026-12-05 and 2026-12-09, not built yet). A
  supervised run's limit takes the reset time the harness names in its structured output,
  built only after a real limit of Codex and of Claude Code has been captured; an
  interactive session left open at its limit is reported `rate_limited` (`detail:
  limit_open`) when the pane's limit message, the hub's `not_listening` and an idle harness
  agree, and is nudged once after the reset instead of being restarted as hung (after the
  nudge, a limit message written anew continues the limit until the next reset, work ends
  it, and an unchanged screen goes to the normal hang check; the check lasts at most an
  hour, a nudge typed up to 3 minutes late still fits within the 24-hour bound, a paused or dormant agent is not nudged, and a limit line already seen at a wake-up
  does not start a second limit); the
  runner's placement read carries a self-set limit's end (`session.limit_until`) so the
  session is woken then, and `member_limit_ended` is sent at every self-set limit's end;
  `maity limit` gains `--clear` and `--project`.

### Fixed

- docs: §6.12 names the agent's owner beside the coordinator as an audience of
  `member_limit_ended`, as the event table and the hub already have it.
