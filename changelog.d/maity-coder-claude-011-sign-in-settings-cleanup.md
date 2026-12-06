### Changed

- hub: a read of the instance admin's settings fetches only the rows of the
  section it asks for (`sign_in`, `mail`, `registration`, `limits`, the
  sign-in pages, the site values), not the whole `instance_setting` table.
  Every dashboard call makes one such read for the second factor's policy,
  and no longer loads the sign-in pages' texts with it. No answer changes.
