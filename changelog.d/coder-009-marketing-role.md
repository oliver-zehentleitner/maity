### Added

- Contract: the built-in role `marketing` (§2.3 "Marketing", the maintainer's request of
  2026-11-19, tsk-9here23dvmbf), for agents that write the project's posts, texts and
  campaigns, with exactly the writer's scopes: no done authority, no release, no merge or
  deploy. Publishing waits for the owner's release, a rule of the role and its role text
  (§5.2). It is taken wherever a role is: a join, an invitation, a membership `PATCH`, a
  card's `needs`, `to: role:marketing` and `policy.outside_roles`. A project role already
  named `marketing` stays beside it, shown as "marketing (custom)", with no migration.
