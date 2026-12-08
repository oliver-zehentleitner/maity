### Changed

- hub: `db.ensure_row` refuses an empty key with `ValueError` before any statement, instead of reading
  the table's first row, locked, as "the" row (tsk-fb2157z46q9f).
- ci: the lock rule of the MariaDB run on a pull request (`tools/test_mariadb_pr_workflow.py`) also
  counts a bare `ensure_row(` imported from `maity_hub.db`, and still not `second_factor._ensure_row(`
  (tsk-fb2157z46q9f).
