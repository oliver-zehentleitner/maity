### Added

- cli: `maity git push` under Codex reads the `push` and `push_ssh` records from the
  directory `MAITY_PUSH_RECORDS` names and pushes to a GitLab repository over ssh, with the
  checks and the ssh argument list of every other placement. The value must be the
  placement's own directory in the layout of the agents' files
  (`…/agents/<placement id>/git`), outside the clone and its scratch, reached through no
  link; anything else, and a directory maity cannot look at from inside the sandbox, is
  refused in words. Without the variable, and for a GitHub repository, `maity git push`
  refuses under Codex as before. Nothing sets the variable yet, so nothing changes for a
  placement today; the service's side follows. Under Codex these checks are no boundary:
  the sandbox and the forge's rules for the push key are (tsk-5q42s9vjf25v, part 1).
