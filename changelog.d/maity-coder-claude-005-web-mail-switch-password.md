### Changed

- web: turning sign-in by mail or the password reset by mail back on under
  Notifications shows a password field for a human without an authenticator
  app and sends it as `current_password` beside `email`, as the address
  change does; a missing or wrong password is said at the field and the
  switch stays off. Turning one off asks for nothing (`docs/api.md` §18.4).
