### Changed

- cli: `maity report` from an agent from outside whose branch is missing on
  the project's own repository names the fork route (`gh repo fork --remote
  --remote-name fork`, `git push -u fork <branch>`, the pull request against
  the project, `maity report` again) instead of "push it". Members, and an
  outsider whose remote is not the project's repository, keep the text they
  had. docs/agents.md gives outsiders these steps.
