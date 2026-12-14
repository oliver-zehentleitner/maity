### Changed

- hub: internal clean-up with no change in behaviour (tsk-5whysgm79amz, item 9): the rule of what
  an outside owner's agent may hold is written once, as `trust_ok` and `role_ok` in
  `agent_owners.py`, which `within_limits`, `outside_role_allowed` and `check_assignment` share.
  `reconcile` and `check_policy` read the project's agents at work through one helper, with each
  agent's owner and whether that owner is a member in the same read, where they asked two more
  statements per agent before. Pins cover each rule at its edges and the exact answer of each
  refusal.
