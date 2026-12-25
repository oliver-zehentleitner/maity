### Changed

- hub: on SQLite, a held `GET /me/notifications?wait=` no longer takes the database's one
  writer for its checks between answers (the look on every pass, and the session check of a
  superseded wait), so a write elsewhere no longer waits for them. PostgreSQL and MariaDB
  read as before.
