### Changed

- hub: on SQLite, `GET /me/export` and the bell (`GET /me/notifications`, and the choosing
  and counting of `POST /me/notifications/read`) read in a read-only transaction and no
  longer hold the database's one writer while they read, so a write elsewhere commits at
  once instead of waiting for them. Each still reads one moment, and PostgreSQL and MariaDB
  read at REPEATABLE READ as before. A stored notification position (a vector past 4096
  characters) and the last use of one are now written just after the bell's read.
