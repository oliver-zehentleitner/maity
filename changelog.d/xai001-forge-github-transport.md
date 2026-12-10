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
  the call answers at all. A spent JWT budget holds no probe read. The OAuth code exchange on
  github.com counts against no budget: it is no read of the API and carries none of its
  rate limit headers.
