### Added

- cli: `maity gh pr enqueue <number> --match-head-commit <sha> --subject <text>
  (--body <text> | --body-file <file>)`, a placed lead's merge on a base branch
  with a merge queue. It refuses unless the queue squashes (its configuration,
  or a repository that allows squash merging only), the pull request is not
  queued yet and its head is the one named. It sets the title and body, reads
  the head again, prints the account the squash is credited to and the
  subject, and enqueues with that head as the expected one.
  `maity gh pr dequeue <number>` takes a pull request out of the queue.

### Changed

- cli: `maity gh pr merge`'s refusal on a base branch with a merge queue names
  `maity gh pr enqueue`.
