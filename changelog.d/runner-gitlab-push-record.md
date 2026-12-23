### Added

- runner: a Claude Code placement that starts with its sandbox on, on the local backend, of a
  GitLab repository whose grant has a `push_key` now pushes with `maity git push`. At its start
  the runner starts one `ssh-agent` for the placement as the agents' user, hands it the key on
  standard input and then writes the `push_ssh` record that names the agent's socket; the
  record is read back with maity's own reader before. A placement without a live session has
  neither: in the tick that sees the session gone, whatever ended it, at the next start and
  when a start fails after the offer, the record is emptied before the agent is ended. A
  start that gets no key withdraws what an earlier start left first, and where the runner
  cannot make sure that an earlier record is empty, the start fails and is tried again
  instead of beginning a session beside it. Every start on the local backend makes that one
  look at its placement's record, also where the configuration names no `push_key` (it may
  have before a restart). The runner's log
  says `push key: offered (SHA256:…)` with the key's public fingerprint, or
  `push key: none (…)` with the reason.
- runner: `maity-runner check` says, for a configuration with a `push_key`, who gets a push
  key and who does not yet (Codex, opencode, agy, an ssh host, each with its reason), whether
  `ssh` is on the runner's PATH and `ssh-agent` and `ssh-add` on the agents', and the path the
  agent's socket gets, or why that path gets no key. It builds the record a start would write
  and reports as an error a repository whose host keys make it longer than the 16384 bytes
  `maity git push` reads.
- docs: `docs/runners.md` step 7 has how to make a push key and the `known_hosts` file for a
  GitLab repository.

### Changed

- runner: in such a placement `git push` and `git -C <clone> push` are denied, as for a GitHub
  repository, and the start prompt names `maity git push origin <branch>`; its part about
  merge requests no longer names the agent's own `git push`. A GitLab placement that gets no
  push key, and every GitHub placement, keeps its rules and its prompt.
- runner: `check` no longer warns that no agent is started for a `push_key`.
- cli: `gitpush.ssh_record` reads the record's lines through `ssh_record_fields`, which the
  runner uses too; what `maity git push` accepts is unchanged.

### Security

- runner: every push key's file is among the paths a sandboxed session may not read or write.
  In the `single` layout, where the agents' user owns that file, this deny is what keeps it
  from a sandboxed command.
