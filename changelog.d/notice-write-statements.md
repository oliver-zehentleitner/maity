### Changed

- hub: a message's POST sends five statements fewer (a notice on SQLite: 26 before, 21
  after). Expired `Idempotency-Key` rows are deleted once an hour by a worker of their own
  instead of on every write with a key, a key is stored in one statement on PostgreSQL and
  SQLite (MariaDB and MySQL keep their savepoint), the writer's membership is not read a second
  time for the check-in, and the posted event's answer is built from the row as written instead
  of read back. A key reused after its 24 hours runs again as before.
