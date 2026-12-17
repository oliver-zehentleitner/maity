### Changed

- hub: every request to GitHub goes through one transport (`forge.request`): the probe's
  reads, the GitHub App's calls and the OAuth code exchange send the same headers, detect a
  rate limit the same way and map failures the same way. Modules outside the forge use public
  reads (`Forge.read_repository`, `Forge.visibility`, `GitHubApp.user`), and the uncached
  check whether a repository is public exists once (§11.4, §11.5).
- hub: the GitHub App's calls now count against a forge budget (§11.4 **Rate limits**): a call
  with an installation token, a user's OAuth token or an owner's token against that token's
  own budget (the one the probe's reads with it use), the App's JWT calls against one budget
  per App. A spent budget sends nothing and answers `forge_unavailable` with `retry_at` where
  the call answers at all. A spent JWT budget holds no read of a project whose installation
  token is in hand. Choosing a project's reader (the installation lookup, an expired token's
  mint) needs the JWT: while that budget is spent the installation this process last found
  for the repository (at most an hour old, checked against the link as a fresh one) stands in
  for the lookup, what is chosen with it is kept, and what it read answered, no longer than it
  stands in (a read that ends after that moment is answered as `forge_unavailable`, with
  none of what it read), and a project nothing is known for reads without a token until the budget is
  back. A due owner check of a link on a forge organisation is not started, and its cadence
  not used up, while that budget is spent. The OAuth code exchange on github.com counts against no budget: it is no read of the
  API and carries none of its rate limit headers.
- hub: a forge's rate limit headers are stored only when usable (a finite count up to
  2^31 - 1, a reset at most a day ahead, a `Retry-After` above 0 and at most a day);
  anything else holds a spent source for the usual interval instead of storing a time no
  datetime holds that would fail every later read. A stored hold or window that cannot be a
  time is healed when read: one hold of the usual interval, written back once, then it
  lapses, also when the shared row cannot be rewritten. A shared row whose stored time is no
  time is not kept by a later write either, and such a write takes its own count with its
  own reset, so the count and the reset are the same whichever of a write and the repair of
  the row comes first.
- hub: the budget source of a token and that of an App's JWT calls are digests of texts
  that start `token:` and `app:`, so no token is an App's source. Budget rows stored under the earlier
  keys are not migrated: they stay unread and are deleted by the sweep of sources not seen
  for two hours.
- hub: a shared forge budget that cannot be written or read logs the kind of the failure
  alone, never the chained forge answer.
