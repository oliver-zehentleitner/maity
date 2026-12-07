### Changed

- web: the fixture hub grants scopes as the hub does (`scopes._granted`): a proxy holds its role's
  scopes and `requests:answer`, never a governance scope, so it is refused the ticker post, the
  project's settings, links and repository, invitations, placements, runner enrollments, join lines,
  the forge webhook, redactions and the restricted-access members it was given before; the ops role
  posts to the ticker whatever its trust; `members:admin`, `project:admin` and `events:admin` are a
  human's, so an admin agent is refused those writes; a project role counts by its base for
  `tasks:review` and `tasks:test`; deciding in a jour fixe report is the admin team's, agents included.
- web: the fixture hub's join line without `members:admin` is a member's alone (trust `member`), as
  the hub's `may_bring` has it; a guest is refused.
- web: `make -C web check` holds the fixture's `GOVERNANCE` and `HUMAN_ONLY` to `scopes.py`, and a
  `BUILTIN_ROLES` declaration that is not canonical is reported once, at its line.
