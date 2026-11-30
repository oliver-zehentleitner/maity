### Changed

- ci: the `helm` job runs `deploy/scripts/test-helm-upgrade.sh` before the chart checks, so
  the upgrade script's failure paths (stub `kubectl`, `helm` and `cosign`, and the runner's
  real Helm 3 or 4 against a stand-in API) are tested on every change under `deploy/`;
  nothing ran them before. The test now accepts Helm 4 for its real-Helm cases (it took only
  Helm 3, so they were skipped on the runner's Helm 4), and the job sets `REQUIRE_REAL_HELM=1`,
  so a runner without a usable Helm fails the job instead of skipping them.

### Fixed

- docs: the CI workflow's header no longer lists MariaDB among its suites (it runs in
  `hub-mariadb.yml`), the self-hosted runner README no longer says all three database jobs of
  a push run side by side, the hub's packaging context counts five locks, not four, and the
  context entry on Python 3.11 is narrowed to the CLI, with the hub's 3.12 floor recorded
  beside it.
