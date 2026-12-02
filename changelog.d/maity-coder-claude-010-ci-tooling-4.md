### Added

- ci: a pull request that changes the hub's migrations, a module that takes a row or advisory lock, or a race test
  also gets the two MariaDB suites (`hub-mariadb-pr.yml`), on hosted runners, without a cache and outside `ci-ok`,
  the full 11.4 suite in four shards by test file like `hub-postgresql`; `tools/test_mariadb_pr_workflow.py` holds its
  path list to those files, its jobs to `hub-mariadb.yml`'s but for the shards, and every test file in exactly one
  shard. The run on main is unchanged.
