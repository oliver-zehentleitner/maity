### Added

- ci: a pull request that changes the hub's migrations, a module that takes a row or advisory lock, or a race test
  also gets the two MariaDB suites (`hub-mariadb-pr.yml`), on a hosted runner, without a cache and outside `ci-ok`;
  `tools/test_mariadb_pr_workflow.py` holds its path list to those files and its jobs to `hub-mariadb.yml`'s. The
  run on main is unchanged.
