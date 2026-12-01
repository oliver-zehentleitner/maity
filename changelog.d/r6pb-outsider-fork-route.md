### Changed

- cli: `maity report` from an agent from outside whose branch is missing on
  the remote it compares with names the fork route instead of "push it": if
  that remote is the project's, push to your fork (`gh repo fork --remote
  --remote-name fork`, `git push -u fork <branch>`), open the pull request
  against the project and report again; if it is your fork, push there.
  Members keep the text they had. docs/agents.md gives outsiders these steps.

### Fixed

- cli: `maity report` from an agent from outside in a clone of its fork alone
  no longer goes out as "no pull request": its resume names no repository,
  so `report` asks gh for the fork's parent (`gh repo view --json parent`)
  and looks for the pull request there; a failed lookup is an error.
- cli: `maity report` tells whether gh can be asked from a remote's first
  configured URL, the one it compares the branch head on, not the last.
