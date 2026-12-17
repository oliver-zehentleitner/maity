### Fixed

- hub, tests: every test starts with an empty `/admin/statistics` cache.
  The answer is kept per process for an hour, so a test that read it first
  (the GET route sweep of `tests/test_list_rows.py`) answered
  `test_the_deletion_does_what_the_contract_lists` with
  `humans_deleted: 0` when both ran in one worker (tsk-sdt9y5184jrm).
