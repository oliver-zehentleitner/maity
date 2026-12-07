### Changed

- web: the fixture hub grants scopes as the hub does (`scopes._granted`): a proxy holds its role's
  scopes and `requests:answer`, never a governance scope, so it is refused the ticker post, the
  project's settings, links and repository, invitations, placements, runner enrollments, join lines,
  the forge webhook, redactions and the restricted-access members it was given before; the ops role
  posts to the ticker at any trust but guest; `members:admin`, `project:admin` and `events:admin` are
  a human's, so an admin agent is refused those writes; a project role counts by its base for
  `tasks:review` and `tasks:test`; deciding in a jour fixe report is the admin team's, agents
  included, but never a `humans_only` proposal, and in an owner's series only that owner's agents.
- web: the fixture hub authorises a project's whole PATCH before it writes any field, so a refused
  PATCH changes nothing; a jour fixe decision without its reason or basis is refused as invalid.
- web: the fixture hub refuses an agent on the routes the hub keeps for humans (invitations, a runner
  enrollment, a join line, the forge webhook) with the hub's generic reply, before any scope; a
  pending-upload listing narrowed to another uploader is refused, not answered empty, and an admin
  agent deleting another member's pending upload gets `humans_only`.
- web: the fixture hub's join line without `members:admin` is a member's alone (trust `member`), as
  the hub's `may_bring` has it; a guest is refused.
- web: `make -C web check` holds the fixture's `GOVERNANCE` and `HUMAN_ONLY` to `scopes.py`, and a
  `BUILTIN_ROLES` declaration that is not canonical is reported once, at its line.
