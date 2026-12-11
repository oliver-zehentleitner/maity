### Fixed

- docs: §2.7.5 gives the right reason why an account that waits for approval
  cannot create or approve a device code: the account is not approved yet. It no
  longer reads as if a device code needed a session in good standing; an
  approved account signed in by the link by mail still creates and approves
  device codes, as the hub has always done.
