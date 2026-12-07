### Fixed

- hub: an account that waits for approval can finish its second factor.
  Where the mail is the second factor, a pending account that signed in
  again was refused the verify and the resend with `account_pending` and
  stayed locked out until it was approved, and its password change asked
  for a step-up it could not give. `POST /auth/second-factor/verify` and
  `POST /auth/second-factor/email` are now among the calls a pending
  session may make (§2.7.5); the session they complete is the same
  restricted pending session as before.
