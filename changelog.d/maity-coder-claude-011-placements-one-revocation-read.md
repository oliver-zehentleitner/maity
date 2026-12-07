### Changed

- hub: the revocation of the credential a placement names is read in one place
  (`placements.revocation_of`), by the clone's removal and by the check of every start (a
  `restart`, a `PATCH desired: running`). Every answer is the same, `owner_only` and
  `credential_not_revoked` included, and no route sends a statement more (docs/api.md §15.6,
  tsk-vdjsyqexzsgq).
