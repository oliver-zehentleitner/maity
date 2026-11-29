### Fixed

- cli: the runner lists a clone's `.git` on the agents' side (another user, an ssh host)
  with POSIX `find` options only, so a BSD, macOS or busybox host no longer refuses every
  start as no plain clone, and it stops reading one entry past the clone check's limit
  instead of walking a huge `.git` whole first (tsk-1xv8fjfzbh93).
- cli: the runner calls `realpath` on the agents' side without options, so a host with
  busybox's userland (Alpine) resolves agy's binary and the other clones' credential
  places, and starts agents that need agy's or Codex's sandbox (tsk-3kzcxy6j37xw).
- cli: `maity runner check` measures ssh's connection sockets against the runner system's
  own socket path limit (103 bytes on macOS and the BSDs, 107 on Linux), so a `state_dir`
  too long for ssh on macOS is named before ssh fails to bind (tsk-yep9ahkfe4j0).
- cli: the placement-start prune removes a leftover subagent worktree that holds a
  read-only directory (a build tool's cache), instead of skipping the prune and leaving
  the clone refused; one it still cannot remove is named in the runner's log and the
  rest go
  (tsk-9352edeh9r09).
