### Added

- web: the login page offers **Sign in with GitHub** and **Sign in with GitLab** for each
  provider the hub lists in `GET /auth/methods` (none while the providers are off, the
  default). A click starts the hub's flow with the page's `next` and goes to the provider
  only by a plain https address; a provider switched off meanwhile and a rate limit are
  said in words.

### Changed

- web: a sign-in with GitHub or GitLab that is not confirmed raises the banner in every
  other session, as a mail sign-in does ("New sign-in with GitHub: …"), and the sessions
  name the provider (an unknown one by its id) and a completed registration.
