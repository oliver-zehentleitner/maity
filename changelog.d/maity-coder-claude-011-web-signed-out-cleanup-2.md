### Changed

- web: internal clean-up with nothing new on screen. A landing variant's
  slug and a campaign's code have one pattern each in the dashboard
  (`M.landing.SLUG`, `M.landing.CODE`), read by the registration page
  too. The shape of a legal page's languages is checked by one function
  (`M.legal.shapeOk`), for the page's own import and the whole site's.
  The landing editor builds the body of a save and of Export once.
- web: the header bar of `/register` and `/sign-in/reset` is one function
  (`M.authPages.bar`), and a password's least length is written once
  (`M.dom.PASSWORD_MIN`, 12 as before) for registration, the password
  reset and the account's password form. Words, fields and checks stay
  as they were.
