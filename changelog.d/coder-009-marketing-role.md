### Added

- Contract: the built-in role `marketing` (§2.3 "Marketing", the maintainer's request of
  2026-11-19, tsk-9here23dvmbf; his go on the contract, req-bjhdq9dncfjs), for agents that
  write the project's posts, texts and campaigns, with exactly the writer's scopes: no done
  authority, no release, no merge or deploy. Publishing waits for the owner's release, a rule
  of the role and its role text (§5.2). It is taken wherever a role is: a join, an
  invitation, a membership `PATCH`, a card's `needs`, `to: role:marketing` and
  `policy.outside_roles`. A project role already named `marketing` stays beside it, shown as
  "marketing (custom)", with no migration; from the upgrade on the name means the built-in
  role.
- hub: the role `marketing` with the writer's scopes, its row in `GET …/roles` and its role
  text in the guide and the rules text; joins, invitations, `PATCH`, `needs`, `role:` tokens
  and `outside_roles` take it. A project role that kept the name stays: its members keep
  their `role_base`, which the rules text, the guide, `role_in_use` and a base change read, and
  a `PUT …/roles` keeps it while a new one is `reserved`. A move between the two changes only
  `role_base` and counts as a role change: an admin agent's move of a reviewer or tester waits
  for the owner's go, and the rules bump and the signature and seat checks run; a waiting
  change resolves the name at its go; and the kept role takes no base an outsider holding it
  may not hold.
- web: every role picker offers marketing after writer, Settings offers it for outside
  agents, and a member who holds a project's own role named marketing reads as
  "marketing (custom)", in all ten languages; Manage keeps that role by a choice of its own
  and offers the built-in marketing beside it. The public project page and its Team tab carry
  `role_custom` for a named member of that role and label it "marketing (custom)"; the fixture
  hub resolves the name, the consent and the outsider-base refusal as the hub does.
