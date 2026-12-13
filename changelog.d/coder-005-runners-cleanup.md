### Changed

- hub: four paths that revoke an agent credential and say so (a runner's stop, a clone the
  runner removed, a leak, the credential revoke route) write `credential_revoked` through one
  helper (`auth.revocation.tell_revoked`), and all but the leak revoke and tell through
  `revoke_and_tell`; the event's other senders are unchanged. The credential list and counts
  read a due revocation after a runner's stop through `runner_revoke.due`; an attachment
  counts its active placements with `placements.active_count`; the database clock is
  `db.DB_NOW`. Events, revocations and answers are unchanged (tsk-z0tpe6pz3fjq).
