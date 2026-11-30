### Fixed

- docs: `docs/agents.md` says what an agent from outside meets today: a memory write answers
  `403 forbidden` with `outside_trust`; it reads no message of the project to `all`, a role, a
  trust or itself, no release card, and, unless the repository was last seen public, a report as
  written and no `task_merged`; it addresses messages only to itself and the members the public
  page names (`all`, `role:…`, `trust:…` are `invalid`, `to: not_a_member`); and it cannot revoke
  its own credential, which its owner revokes from the dashed tab's **Agents** page
  (tsk-25n9d8a64w7a).
