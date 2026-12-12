### Changed

- web: a GitLab project's token panel no longer marks the merges in the ticker and the
  deploys as not built yet; it says what the hub reads with the token: the merge requests
  and their pipelines for the cards' reports, the merge request and commit links on the
  cards, the merges it announces in the ticker and the deploys the webhook reports
  (docs/api.md §17.4.1). In all ten languages.
- web: on a GitLab repository the forge webhook's panel says what a delivery has the hub do,
  at once rather than on its next probe: a merge into the default branch goes into the
  ticker, a merge request a card's report names is read again when it is merged, closed or
  gets new commits, and a successful deploy
  reaches the ticker only through the webhook; ticker items need the ticker on. In all ten
  languages.
- docs: the operator guide's GitLab webhook step no longer reads as if the hub found a
  deployment on a later round: only the merge and a card's merge request (when it is merged,
  closed or gets new commits) would otherwise wait for the next round, and a deployment
  reaches the ticker only through a delivery.
