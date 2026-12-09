### Changed

- hub: a presented `maity_session` value is read in one place, `auth.caller.presented_hash`
  (none for an absent, empty or non-ASCII value), and the live-row lookup of `has_live_session`
  is `auth.caller.live_session_row`. Every reader answers as before: a non-ASCII or empty value
  names no session, an ended or expired session is not live. The mail sign-in's session check
  takes the hash before it connects, as before, so a request without a usable cookie takes no
  database connection (tsk-ftmhm1b15nek).
