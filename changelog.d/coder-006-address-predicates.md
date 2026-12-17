### Changed

- hub: internal clean-up with no change in behaviour (tsk-358e999n5gm1): whether a mail
  address is verified and in use, whether a settings row holds its address (verified or
  disabled), and which human holds a normalized address are each one helper in
  `notifications.address` (`is_verified`, `holds_address`, `holder_of`), used where the hub
  wrote the same check by hand: the mail factor's and the account deletion's address, the
  notification mail pass, the mail sign-in and the password reset, the admin's test send, the
  hard-failure count, and the address change, removal, verification and claim. Every check
  answers as before, in the same order.
