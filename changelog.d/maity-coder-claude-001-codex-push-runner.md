### Added

- runner: a sandboxed Codex placement of a GitLab repository with a push key, on the local
  backend, now gets the key, and its `maity git push origin <branch>` pushes: the runner marks
  the clone's `.git/maity` (`push_requests`, `v1`), keeps the placement's records in
  `agents/<placement id>/git` as for Claude Code, and each tick serves at most one push request
  per placement in a thread of its own (`maity.runner.pushserve`, as the agents' user), running
  `maity git push` outside the sandbox with every check and writing the answer back. The tick
  never waits for a push. The key's agent and socket never reach the sandbox; the mark,
  requests and answers are cleared at each start and once the session is gone. The start
  prompt names `maity git push` and its wait of up to 605 s (tsk-jwjs3hsnjjsp, part 2).

### Security

- Upgrade note: on GitLab, protect the default branch (`main`) so that a push key, which
  `maity git push` uses only for other branches, cannot write it through any other route.
