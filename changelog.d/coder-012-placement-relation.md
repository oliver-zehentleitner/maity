### Changed

- hub: who may create, change, start, stop, restart or remove a placement
  is decided by the caller's relation to the placement's runner (its owner
  with or without `members:admin`, an agent of that owner, or none) and one
  table of what each relation, the agent profile's owner, `agents:propose`
  and `members:admin` let through, in `placement_access`. An internal
  clean-up: no answer, refusal order or statement count changes, and an
  agent's side of the runner is still read only where a creation, a change
  of spec, a start or a restart asks for it.
