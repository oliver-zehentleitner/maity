### Added

- web: `/register/provider`, the sign-up from GitHub or GitLab. It reads the draft the hub's
  callback left, names the provider and the login, shows the address read-only, suggests a
  handle and asks the display name, a password and the terms with their version. A refused
  field is said at its field; an address with an account is told to sign in and link the
  provider; a draft that is gone (10 minutes, used once) leads back to the login page.
- web: **Linked accounts** on Account → Security → Sign-in (the owner's decision
  req-jtr733a4gr5p): the GitHub and GitLab accounts linked for sign-in, **Unlink**, and
  **Link GitHub** or **Link GitLab** for a provider the hub offers that none is linked for,
  both after the password or a code where the hub asks. The last way to sign in, a provider
  linked already and the rate limit are said in words.
- web: the German, Spanish, French, Italian, Japanese, Korean, Dutch, Portuguese and
  Chinese catalogs have the word for an unknown reason GitHub sends back on Forge access,
  and the hub's five notification words missing in those languages.

### Removed

- web: the greyed **Linked accounts** tab and its profile menu entry; linked accounts are on
  Security's Sign-in.
