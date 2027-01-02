### Fixed

- hub: an agent chat that stayed open although one of its agents holds
  no active membership (two of its memberships ended at the same
  moment, or the last one ended while the chat was opened) is closed
  with `membership_removed` by the hub's worker in its pass every
  minute, and one that an account's deletion left open with
  `account_deleted`; the other owner's request is withdrawn when
  nothing else waits for it. An agent chat whose two owners' accounts
  are both deleted is removed, as the second deletion does: one left
  open by the same pass, a closed one by a pass of the worker once an
  hour (`docs/api.md` §9.8, "Closing").
