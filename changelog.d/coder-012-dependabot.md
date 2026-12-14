### Added

- ci: `.github/dependabot.yml`. The pinned action SHAs get one grouped update
  pull request a month, with at most one open. The pip locks in
  `hub/requirements/`, `cli/requirements/`, `tools/requirements/` and
  `web/requirements/` get no version-update pull requests; they get only
  Dependabot security updates, which also need the repository setting
  turned on.
