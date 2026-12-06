### Changed

- hub: a read of the instance admin's settings fetches the candidate rows of
  the section it asks for by the section's prefix (`sign_in`, `mail`,
  `registration`, `limits`, the sign-in pages, the site values), not the
  whole `instance_setting` table; the answer is exact as before, the names
  compared again after the read. Every dashboard call makes one such read
  for the second factor's policy, and no longer loads the sign-in pages'
  texts with it. No answer changes.
- hub: whether the hub can send mail now (the mail settings complete and
  enabled) is asked through one function by the mail factor, the second
  factor's reset, registration, the sign-in settings' view, the outbox and
  the notification mailer. No answer changes; the notification settings'
  `mail_available` keeps looking at `complete` alone.
