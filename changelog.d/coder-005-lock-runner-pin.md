### Changed

- ci: `make -C cli lock-check` also holds `cli/runner/pyproject.toml`'s `[build-system]`
  setuptools pin to `requirements/release.in`'s, as it already did for `cli/pyproject.toml`,
  so a `make lock` that moves setuptools fails the check until the runner package's pin
  moves too; before, `release-build` would have built that package without isolation
  against a setuptools other than the one its sdist names (tsk-xtx738c5hatx).
