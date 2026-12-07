### Fixed

- hub: a session of an account that waits for approval is no longer in good
  standing, however it was made, as the contract has said since registration
  (docs/api.md §2.7.5). `GET /auth/sessions` shows `good_standing: false` for
  each of its sessions, and it ends its sessions under the rules for
  sessions not in good standing (§2.6.5): while a session is younger than
  one hour, `DELETE /auth/sessions/{id}` on an older one is `forbidden` with
  `details.reason: session_too_new`, and `POST /auth/sessions/end-others`
  leaves the older ones. Until now the password of the registration put
  these sessions in good standing. Signing out, ending a newer session and
  changing the password stay as they were; every other call that needs good
  standing was and is `account_pending`. Once the account is approved, the
  same sessions are in good standing from its next call on. Nothing changes
  for an account that does not wait.
