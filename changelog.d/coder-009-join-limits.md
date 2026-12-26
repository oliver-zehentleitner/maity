### Changed

- hub, tests: `test_join_exchange_limits.py` holds that the join exchange re-checks the
  creator under the project lock: a join of a member, an admin or a runner's pickup whose
  creator's seat ended, or whose profile went with its owner's account, makes no membership,
  an outsider's join reads its role's base as it is at the exchange, and a member's own agent
  joins as reconcile keeps it, however `agent_owners` and `outside_roles` changed meanwhile.
  Tests only; the hub is unchanged (tsk-h40bx3vnkrkw).
