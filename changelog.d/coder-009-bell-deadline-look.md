### Changed

- hub: an idle held bell (`GET /me/notifications?wait`) costs about a third of the
  database statements. When it runs out with nothing new, it answers from its last
  read instead of reading everything again (docs/api.md §18.2), and each of its looks
  is one statement instead of about eleven. A change that wakes the bell still
  answers at once. On PostgreSQL an idle bell now looks again with nothing woken only
  at its deadline instead of every 20 seconds, so a change that wakes no bell (a new
  project membership, a session ended on another replica) can show up to about 55
  seconds late instead of 20. Held event waits keep the 20 seconds
  (tsk-03bdryjrp9bt).
