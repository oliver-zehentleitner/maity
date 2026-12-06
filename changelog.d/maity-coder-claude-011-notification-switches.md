### Security

- hub: turning sign-in by mail or the password reset by mail back on in the
  account (`email.sign_in_link`, `email.password_reset` from `false` to `true`
  in `PATCH /me/notification-settings`) needs a session in good standing and
  the second factor within the last 10 minutes, as a change of the verified
  address does, and writes the account record `mail_path_enabled`, a
  `security` item in the bell and in the account export, with no mail of
  its own. Turning one off stays free, and a value sent as it already is
  asks for nothing (`docs/api.md` §2.8.4, §18.4).
- web: the notification settings ask for the second factor in the form when
  one of the two is turned back on, and tell a session that is not in good
  standing why it stays off.
