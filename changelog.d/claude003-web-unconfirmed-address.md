### Added

- web: an account made from GitHub or GitLab whose address is not confirmed yet gets a banner
  at the top of every page: the address, the deadline in the reader's time zone, **Enter the
  code**, **Send the mail again** and **Use another address**; after another account took the
  address it asks for another one. Everything else stays usable (the owner's decision
  req-jtr733a4gr5p); a write that waits for the confirmation says "Please confirm your address
  first."
- web: the mail's link `/account/confirm-address#<token>` confirms the address from the page.
  Opened signed out it goes to the login page, keeps the link and confirms once signed in
  (req-jtr733a4gr5p), a sign-in with GitHub or GitLab included, for which the tab keeps the
  token in `sessionStorage` for at most 15 minutes; the token is never sent in a request line.
  It also works while a project owner must still set up the second factor, a sign-in from the
  link that must set it up first included, and then leads to the setup. A wrong code, a link that no longer works, a deadline passed, an address another
  account took and the day's limit of three mails are said in words.
- web: the second step of a sign-in by mail of such an account offers another address and the
  account's deletion, each with the password; an account waiting for approval can confirm,
  send again and delete itself on its one page; **Your data** deletes such an account at once.

### Changed

- web: a sign-up from GitHub or GitLab under `open` that owes a second factor by mail goes to
  the second step of the sign-in at once.
