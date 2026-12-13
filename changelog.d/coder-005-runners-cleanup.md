### Changed

- hub: every path that revokes an agent credential and says so (a runner's stop, a clone the
  runner removed, a leak, the credential revoke route) writes `credential_revoked` through one
  helper (`auth.revocation.tell_revoked`), and all but the leak revoke and tell through
  `revoke_and_tell`. The credential list and counts read a due revocation after a runner's
  stop through `runner_revoke.due`; an attachment counts its active placements with
  `placements.active_count`; the runner list and a runner's visibility read the projects a
  human administers in one query (`runners.administered_project_ids`); the database clock is
  `db.DB_NOW`. Events, revocations and answers are unchanged (tsk-z0tpe6pz3fjq).
