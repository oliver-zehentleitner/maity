### Added

- cli: `maity glab mr merge <iid> [--match-head-commit <sha>] --subject <text>
  (--body <text> | --body-file <file>)`, a placed lead's squash merge of a
  GitLab merge request on its clone's project. It takes the same grants and
  the same hub reads as `maity gh pr merge` (the role at each call, the
  project's `head_approvals` and, above 0, the hub's approved head) and sends
  the head it settles on as the merge call's `sha` in every case, so GitLab
  refuses once the source branch has moved. Before the call it reads the
  project and the merge request and merges only a fast-forward project
  without a merge train and an open, mergeable merge request that is no
  draft; it never rebases on the server and never sets a merge for later. The
  token is read at each call from the source the runner's `forge_token`
  record names (`v1`, then `file <absolute path>` or `env <NAME>`); this
  version reads a `file` source and refuses an `env` one in words. The
  token is in no output of the command, however an answer of GitLab's
  spells it: `<forge token>` stands in its place. On success it prints
  `merged !<iid> at <sha> as <squash commit>`; when GitLab's answer names
  no full commit id for the squash commit, the line ends after `<sha>`,
  the exit code stays 0 and a line on stderr says so. Not usable yet: no
  runner writes that record until its part is built.

### Changed

- cli: the refusal of `maity gh` on a GitLab repository names
  `maity glab mr merge` instead of saying that maity has no GitLab command.
