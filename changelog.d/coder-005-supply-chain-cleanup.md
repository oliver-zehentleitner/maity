### Changed

- hub: `[build-system]` pins the build backend exactly, `hatchling==1.32.4` (was
  `hatchling>=1.25`), as `requirements/build.in` does, so a build from the sdist uses the
  hatchling the release was built with; `make -C hub lock-check` fails when the two differ
  or either lacks exactly one unconditional exact pin (a wildcard, a marker or a second
  specifier fails, as in the CLI's check of setuptools).
- ci: the lock checks of `hub/`, `cli/`, `web/` and `tools/` run one script,
  `tools/lock_check.py`, which recompiles with each package's own `make lock`; their results
  and output are unchanged.
