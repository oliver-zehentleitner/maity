### Fixed

- web: the smoke's admin-agent cases end with the fixture hub loaded again without `?as=`, and every
  case that sets `?as=` (an admin agent, an owner with trust `member`, a member without
  `tasks:admin`) restores the signed-in view when it ends instead of the search it found, which could
  still hold the admin agent. A smoke assertion after the admin-agent cases checks that a change is
  answered as the signed-in owner's (tsk-ssdf13xreyzq).
