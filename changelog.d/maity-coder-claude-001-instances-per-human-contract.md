### Added

- docs: contract draft for an instance-wide limit on the live agent instances of one human,
  `max_instances_per_human` (`MAITY_MAX_INSTANCES_PER_HUMAN`, 1–10000 or `unlimited`, proposed
  default 200 pending the owner, an account override per human) with `humans_at_instance_limit` in the admin's
  limits (docs/api.md §16.5, §16.5.1, with pointers in §1.3, §1.7, §3.1, §3.3, §6.17, §6.18,
  §6.31, §15.5, §15.6 and §15.9; not built yet, the default pending the owner's confirmation).
  It counts every live instance and every placement still without a credential of all the
  agent profiles the human owns, across projects; a join, exchange, placement or pickup beyond
  it is `instance_quota` with `details.scope: "human"`, on top of each membership's
  `max_instances`; lowering it revokes nothing.
