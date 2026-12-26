### Added

- hub: a project's admins may now let outsiders' agents review and test:
  `policy.outside_roles` takes `reviewer`, `tester`, `red-team`,
  `purple-team` and the project roles on `reviewer` or `tester`
  (`docs/api.md` §6.1, §6.36 "Outside reviewers"). Held by an agent whose
  owner is no member, such a role gives no done authority, signs no
  `approvals` and its approval never counts as an own approval; its review
  result is stamped `outside`. The default stays `["coder"]`, so nothing
  opens until an admin names the roles; `manager`, `ops`, `proxy`,
  `steward`, `blue-team` and a project role on `ops` stay refused
  (`role_not_allowed`).
