### Added

- hub: the ticker announces a GitLab project's merges (GitLab 6/8, docs/api.md §17.4.1 "The
  merge scan"): every 2 minutes, and at once on a `Merge Request Hook` delivery, the merge
  requests merged into the default branch since the scan's cursor, under the one-hour rule
  for a merge the hub did not see while it happened. The item names the merge request
  `!<n>`, links `{repository.url}/-/merge_requests/<n>`, and carries its changed paths (at
  most 300 read, more is `paths_truncated`), the contract's sections and `merge.public`
  (true only for GitLab's `public`).
- hub: a GitLab `Deployment Hook` delivery reads the deployment through the project's token
  and announces a successful one as a `deploy` item, its `log_url` (the job's page) kept only
  on the project's own host.

### Changed

- hub: the merge round leaves out only a GitLab project whose scan is not answered (its
  token's budget spent) or its host's projects (anything else), as the probe's other rounds
  do; a GitHub scan that is not answered still ends the round.
- hub: a deploy item is not written when the project's repository changed while the
  deployment was read.
