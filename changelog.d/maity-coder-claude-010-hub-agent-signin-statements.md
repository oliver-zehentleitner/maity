### Changed

- hub: an agent's call sends fewer statements before its route runs. It
  writes the credential's last use and its presence only when the stored
  time is a minute old, renews leases and moves claims to the live session
  only where the instance holds a claim, resolves its project's name once
  (the route then reads the project's row by its id, in its own
  transaction), and on PostgreSQL reads the nonce epoch with the
  credential. A signed `GET …/tasks` of an instance without a claim sends
  11 statements instead of 19 on SQLite, a notice 27 instead of 37. A
  credential's `last_used_at` may now be up to 60 s older than its latest
  call; of two calls that overlap, one signed and one Bearer, either's
  may be the one stored as `last_used_via` (§10). An agent instance's
  presence, the landing's and the statistics' counts of instances online
  read the stored time from the latest call it may stand for, so an
  instance stays `online` up to 60 s longer, as a member already did. Which listening instance of a team is "idle
  longest" (`wake: next_free`) or has "the most recent call" (the jour
  fixe under `wake: all`) is decided by that stored last use, so two
  instances that called within the same minute may be ordered either way
  (docs/api.md §2.4, §5.3, §6.18, §10, §20.2; tsk-gccb30n012ea).
