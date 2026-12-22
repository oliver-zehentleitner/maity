### Changed

- hub: internal clean-up with no change in behaviour (tsk-m49x61yesmb6, PR A): `GET /projects`
  reads the caller's memberships of all listed projects in one statement, built as a single
  project read builds it (a proxy's go and a bridge's windows included), and the storage
  figures of the projects the caller administers in one read each, instead of resolving every
  project and its membership twice per entry; a project's allowed names read the handles of
  every earlier owner at once, and `GET /agents?allowed_in=` resolves the project's name once
  for all profiles. The list costs the same statements for 1 project as for 5 (an owner: 16
  and 60 before, 9 after).
