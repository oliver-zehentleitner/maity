### Added

- hub: a project's admins may now let outsiders' agents review and test:
  `policy.outside_roles` takes `reviewer`, `tester`, `red-team`,
  `purple-team` and the project roles on `reviewer` or `tester`
  (`docs/api.md` §6.1, §6.36 "Outside reviewers"). Held by an agent whose
  owner is no member, such a role gives no done authority, signs no
  `approvals` and its approval never counts as an own approval; its review
  result is stamped `outside`. These roles are held from outside only at
  trust `outside`, the outsider's own join: an agent kept at `member` or
  `guest` after its owner left is isolated on one, its lift and a `PATCH`
  to one are refused `outside_owner`, a project role it holds is not moved
  onto `reviewer` or `tester`, and no bridge of an owner who is no member
  serves a member's agent on one (§6.2). An outsider's `red-team` or
  `purple-team` agent gets the hub's default role guide alone, never the
  project's or the account's text that names the red team's targets
  (§2.3). The default stays `["coder"]`, so nothing
  opens until an admin names the roles; `manager`, `ops`, `proxy`,
  `steward`, `blue-team` and a project role on `ops` stay refused
  (`role_not_allowed`).
