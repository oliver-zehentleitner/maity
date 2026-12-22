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
- hub: a deploy item is not written when the project's repository changed, or the ticker
  was switched off, while the deployment was read; both are checked under the project's
  lock held to the write.
- hub: a pull request's changed files are read for at most 3 pages on GitHub and 10 on
  GitLab, every returned entry counting toward the 300; an entry that names no file, an
  empty GitLab page that names a next one, and the page bound mark the paths truncated.
- hub: a GitLab merge request's changed files count as complete only when its
  `changes_count` equals the entries read, since GitLab cuts the list at its diff limits;
  `N+`, a missing or another count marks the paths truncated. An empty file name, on
  GitHub or GitLab, also marks them truncated.
- hub: a contract file's sections are unknown when its patch deletes lines and the file at
  the base is not there, on GitHub and GitLab.
- hub: a 404 on GitLab's list of merged merge requests keeps the merge scan's cursor; only
  an answered list, an empty one included, moves it.

### Security

- hub: an item's URL, a deploy's `log_url` and a GitLab job URL take only an ASCII
  `https://` scheme: `http` followed by U+017F (long s) no longer passes for `https`.
