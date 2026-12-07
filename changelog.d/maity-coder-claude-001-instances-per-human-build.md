### Added

- hub: `max_instances_per_human` (`MAITY_MAX_INSTANCES_PER_HUMAN`, 1–10000 or `unlimited`,
  default 200) in `GET`/`PATCH /admin/settings/limits`, with the read-only
  `humans_at_instance_limit`, and as an account override in `/admin/users/{id}/limits`
  (docs/api.md §16.5, §16.5.1). It bounds the live instances of all the agent profiles one
  human owns across every project, an instance in several projects once, plus the active
  placements still without a live credential. A first or `new_instance` join (at creation and
  again at the exchange), a placement's creation or proposal and its pickup beyond it are
  `instance_quota` with `details.scope: "human"`, after the membership's `max_instances`; a
  `replaces` join and a carried-over credential are not gated, a pickup and its exchange count
  their placement once, and lowering the value ends nothing.
- web: the admin's Limits section sets the instances per person and says how many people are
  at or over it; a join or a placement refused by the owner's limit says so in every language
  of the dashboard, without the rulebook link that cannot raise it.

### Changed

- docs: §16.5, §16.5.1, §6.31 and their pointers no longer mark `max_instances_per_human` as
  a contract draft.
