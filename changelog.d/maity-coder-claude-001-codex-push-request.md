### Added

- cli: `maity git push` under Codex hands the push to the runner through a push request in
  the clone's `.git/maity` (`push-request`, answered in `push-answer`), where the runner marks
  that it serves them (`push_requests`): the same local checks, one request at a time, a wait
  of at most 605 s, and the runner's exit code and cleaned output as the call's own. No runner
  serves the request yet, so a Codex placement's `maity git push` still refuses as before
  (tsk-jwjs3hsnjjsp, part 1).
