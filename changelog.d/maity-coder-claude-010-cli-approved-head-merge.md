### Changed

- cli: `maity gh pr merge` merges only the head the hub names as approved
  in a project that sets `policy.head_approvals` above 0: it reads the
  project and the pull request's approved head from the hub, pins the
  merge to exactly that commit, and merges nothing when there is no
  approved head or the hub's answer does not say (`maity: not merged: …`
  with the reason, exit 4). `--match-head-commit` may then be left out,
  and one that names another head is refused. In every other project
  (`head_approvals` at 0, the default, or a hub that does not serve the
  setting yet) the command merges the head named in `--match-head-commit`
  as before, and the option stays required; left out, the command now
  refuses with exit 4 after it has asked the hub, no longer with a usage
  error. The merge now needs the hub to answer for the project as well as
  for the role. Upgrade: the change is in `maity` alone; no runner record
  and no placement changes.
