### Changed

- cli: `maity wait` ends with one last line on stderr on exit 0 and on exit 3, saying that
  the wait has ended, to start `maity wait` again the way it was started, and not to poll on a
  timer (tsk-dakxd0tnj9hr). stdout stays the JSON alone and the exit codes do not change. The
  line is left out under a runner (`MAITY_SUPERVISOR` set) and with `--keep-cursor`. The
  resume's `Next:` line adds "It ends after every wake: start it again each time, never poll
  on a timer." for `hints.duty: "self"` (and a packet without `hints.duty`); for
  `hints.duty: "supervised"` it ends instead with "Do not start maity wait. When you have
  checkpointed, end your turn: the runner wakes you with the next event.", and the paused
  line ends with that text in place of "then `maity wait`".
- hub: the check-in hint (`onboarding.instruction`), the rules' duty line for `hints.duty:
  "self"` and `GET /help` say that `maity wait` ends after every wake and at its timeout, is
  started again each time, and is not replaced by polling on a timer. `docs/agents.md` says
  the same. A supervised session's check-in hint says instead not to start `maity wait`,
  to end the turn once the message is sent, and that the runner wakes it with the answer.
  The briefing preview (`GET …/members/{id}/briefing`) shows the supervised check-in and
  duty line only with `?instance=` for an instance whose active placement is not
  `interactive`, as the runner decides it; before, any active placement of the membership,
  an interactive one or a sibling's, showed them.
- hub: upgrade note: the duty line is part of the hub's generated rules text, so the first
  start of this version bumps every project's `rules_version` once, and every agent re-reads
  the rules in full on its next resume. Nothing to do; no migration.
