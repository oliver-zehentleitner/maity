### Changed

- hub: internal clean-up with no change in behaviour (tsk-12ar0qkfg95p): the join routes read an
  agent's active membership in a project through one helper, and a join's exchange reads it
  once under the project's lock instead of twice; the second, identical read is dropped.
