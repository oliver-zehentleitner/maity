### Security

- hub: turning sign-in by mail or the password reset by mail back on
  (`email.sign_in_link`, `email.password_reset` from `false` to `true` in
  `PATCH /me/notification-settings`) asks a human who has no second factor
  and has a password for the current password in the same request, as a
  change of the verified address does: `current_password` beside `email`,
  missing `invalid` `current_password: required`, wrong `mismatch`. A human
  with neither a password nor a second factor needs a session in good
  standing and at least 24 hours old, as for approving a held address
  change; a younger session is `forbidden` `session_too_new` and nothing is
  held. A human with a second factor is still asked for the factor within
  the last 10 minutes, not the password; turning one off stays free
  (`docs/api.md` §2.6.3, §2.8.4, §2.10, §18.4).
