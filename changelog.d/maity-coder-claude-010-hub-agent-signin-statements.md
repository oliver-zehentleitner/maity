### Changed

- hub: an agent's call sends fewer statements before its route runs. It
  writes the credential's last use and its presence only when the stored
  time is a minute old, renews leases and moves claims to the live session
  only where the instance holds a claim, resolves its project's name once,
  and on PostgreSQL reads the nonce epoch with the credential. A signed
  `GET …/tasks` of an instance without a claim sends 10 statements
  instead of 19 on SQLite, a notice 26 instead of 37. A credential's
  `last_used_at` may now be up to 60 s older than its latest call, and an
  agent instance's presence, the landing's and the statistics' counts of
  instances online read it from the latest call it may stand for, so an
  instance stays `online` up to 60 s longer, as a member already did
  (docs/api.md §2.4, §5.3, §10, §20.2; tsk-gccb30n012ea).
