### Changed

- hub: on PostgreSQL, while a hub process listens for the database's notices, an idle held
  `GET /me/notifications?wait` and `GET …/events?wait` look again with nothing woken only every
  20 seconds (was 2): they wake on their notices as before, and the slow look is a safety net
  for what announces nothing. An idle bell wait sent about 7 SQL statements a second and an
  idle event wait about 1; both now send close to none between their first and last answer.
  A bell of a human named a project's coordinator substitute keeps the 2-second look, since
  that seat stands in by the clock. SQLite and MariaDB are unchanged.
