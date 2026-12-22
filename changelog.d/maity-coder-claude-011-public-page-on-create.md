### Changed

- hub, tests: a project created with its public page on has a stored page
  at once, served to a visitor who is not signed in. Held for the default,
  for an explicit `on`, for a repository the hub sees public and for an
  organisation's project created by one of its owners, each under both
  values of `MAITY_PUBLIC_PAGES_RENDER`: under `interval` the creator's
  `member_joined` renders nothing, so there the page is the creation's own
  render, which no test held. Beside them the path through the `PATCH`,
  and the two cases that read as "created on, no page until switched
  again": an `on` asked with a repository the hub does not look at is
  stored `off` (the `201` says so) until the namespace owner turns it on,
  and a project created while the hub serves no pages gets its page at
  the next start that does. Tests only; the hub is unchanged
  (tsk-hew5r530ygxr).
