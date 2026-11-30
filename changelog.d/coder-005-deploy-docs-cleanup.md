### Changed

- ci: the `helm` job runs `deploy/scripts/test-helm-upgrade.sh` before the chart checks, so
  the upgrade script's failure paths (stub `kubectl`, `helm` and `cosign`, and real Helm 3
  against a stand-in API when the runner has one) are tested on every change under `deploy/`;
  nothing ran them before.

### Fixed

- docs: the CI workflow's header no longer lists MariaDB among its suites (it runs in
  `hub-mariadb.yml`), the self-hosted runner README no longer says all three database jobs of
  a push run side by side, the hub's packaging context counts five locks, not four, and the
  context entry on Python 3.11 is narrowed to the CLI, with the hub's 3.12 floor recorded
  beside it.
