### Changed

- docs: the sign-up with GitHub or GitLab, part 2 (docs/api.md §2.11, new §2.11.9; proposed,
  not decided, not built). The build split into 2a (steps 2 to 4, the draft, the `allowlist`
  and `closed` path) and 2b (the `open` path and unconfirmed accounts), and nine open points
  proposed for the owner's decision: the callback's statuses, the `202` of the sign-up under
  `allowlist` and `closed`, a limit for `GET /auth/oauth/signup`, drafts on a provider turned
  off or a new `start`, the handle suggestion, the reminder mail, which claims void an
  unconfirmed address, the handle check under `allowlist` and `closed`, and how long a draft
  lives; plus one accepted limit for an unconfirmed account whose provider is turned off.
