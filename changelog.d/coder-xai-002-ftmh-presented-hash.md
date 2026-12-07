### Changed

- hub: a presented `maity_session` value is read in one place, `auth.caller.presented_hash`
  (none for an absent, empty or non-ASCII value), and the live-row lookup the mail sign-in
  and `has_live_session` repeated is `auth.caller.live_session_row`. Every reader answers as
  before: a non-ASCII or empty value names no session, an ended or expired session is not live
  (tsk-ftmhm1b15nek).
