### Changed

- web: turning sign-in by mail or the password reset by mail back on under
  Notifications shows a password field for a human the hub asks no second
  factor of (no authenticator app in force, no mail factor; an enrollment
  the instance has turned off counts as none) and sends it as
  `current_password` beside `email`, as the address change does; a missing
  or wrong password is said at the field and the switch stays off. A human with neither a password nor a second factor
  who tries from a session younger than a day is told to use an older one
  (`session_too_new`), and the switch stays off too. Turning one off asks
  for nothing (`docs/api.md` §18.4).
