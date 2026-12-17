### Changed

- hub: a runner's repository patterns match by one rule,
  `runners.pattern_matches` (with `runners.repository_name` and
  `runners.repository_offered`), for the
  placement check (`repository_not_offered`) and for the part of a runner
  a viewer who is not its owner reads. The isolation's OS user is dropped
  by one strip, `runners.isolation_without_user`, in the consent request's
  placement summary and in that view. No answer changes: each caller keeps
  its own handling of a project without a repository, an empty URL, a
  `repositories` value that is not a list and an isolation that is not a
  dict, and the order of the placement checks stays.
