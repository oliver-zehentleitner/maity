### Fixed

- hub: an agent chat that stayed open although one of its agents holds
  no active membership (two of its memberships ended at the same
  moment, or the last one ended while the chat was opened) is closed
  with `membership_removed` by the hub's worker in its pass every
  minute, and one that an account's deletion left open with
  `account_deleted`; the other owner's request is withdrawn when
  nothing else waits for it. The same pass removes an agent chat whose
  two owners' accounts are both deleted, as the second deletion does
  (`docs/api.md` §9.8, "Closing").
