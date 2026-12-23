### Added

- web: first steps over the existing pages. A new account gets a welcome box
  with Start on its empty All projects (an invited member on the project's
  inbox, starting at the agent); a step bar above the view then leads through
  project, repository, agent, card and review, each into the page that already
  does it, and moves on by itself as the browser reads a step done. The state
  is the hub's `first_steps` (`PATCH /me`), so another device goes on where
  the person left; Later, Don't show again, and Show first steps again in
  Your account, Settings. Placeholder pictures in `web/brand/first-steps/`.
- web: the board opens New card for `?new`, taken once.
