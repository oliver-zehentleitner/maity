### Added

- ci: `make -C hub tools-env` installs the tools lock (uv, pip-audit) into an
  environment of its own, the one way CI installs it now: the hub-lock and cli
  jobs no longer install it over their own pins, and the changelog, web-e2e and
  audit jobs share the recipe.
- ci: `release-gate.yml`, the one release gate the three tag workflows
  (release-hub, release-cli, publish-image) call; its arguments live in one
  file instead of three.

### Security

- ci: every `actions/checkout` sets `persist-credentials: false`; the eight
  that still left the job's token in `.git/config` (web, hub-wheel, hub-lock,
  hub-image, helm and join-windows in ci.yml, audit, ktw-lint) no longer do.
  `tools/test_workflows.py` holds every checkout to it.

### Fixed

- ci: every job of every workflow has a `timeout-minutes`; 13 jobs still ran
  to GitHub's six hours on a hang. `tools/test_workflows.py` holds it.
