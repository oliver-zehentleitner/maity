### Changed

- hub: the instance, placement and member-agents quota refusals are built by one helper, and
  a value above its ceiling is refused by one function. A join and a placement past
  `max_instances` now give the same message ("the agent runs as many instances as its
  rulebook allows"), and a policy `PATCH` above a ceiling says "the value is above its
  ceiling" as the member `PATCH` does. Codes, statuses and details are unchanged.
