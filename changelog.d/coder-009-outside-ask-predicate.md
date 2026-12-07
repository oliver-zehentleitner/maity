### Changed

- hub: an outside agent's ask of its owner is written once in SQL (`request_sql.outside_ask`,
  `outside_ask_shape`), read by the events and by the owner's per-project count, and tested
  against the Python rule (`inbox.outside_ask`) on every engine the suite runs on; nobody
  sees a request they did not see before (docs/api.md §7 "An outside asker", tsk-dd1epavb0306).
