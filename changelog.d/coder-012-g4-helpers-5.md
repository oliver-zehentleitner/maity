### Changed

- hub: internal clean-up with no change in behaviour (tsk-12ar0qkfg95p): the join routes read an
  agent's active membership in a project through one helper. An exchange whose join is
  re-checked first (an outsider's join, a member's own agent, or the creator's authority) no
  longer reads that membership a second time after the re-check; other exchanges send the same
  reads as before.
