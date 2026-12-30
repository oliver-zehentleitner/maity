### Changed

- ci: a pull request that changes only Markdown files under `hub/context/`
  no longer starts the hub's jobs, `hub-dist` aside (the sdist carries the
  files), and `hub/README.md` and `hub/loadtest/README.md` no longer start
  the three `hub-postgresql` shards (a new part `pg` of the `changes` job).
  A skipped job counts for `ci-ok` as before; any other file under `hub/`,
  a change of `ci.yml` and every push to main run everything
  (tsk-fcnaxbdmgzhr).

### Fixed

- ci: the `changes` job lists a moved file under its old path too and a
  file name outside ASCII as it is (`--no-renames`,
  `core.quotePath=false`), so a file moved out of `hub/`, or one with such
  a name, starts the jobs of its part (tsk-fcnaxbdmgzhr).
