### Added

- ci: `.github/dependabot.yml`. The pinned action SHAs get one grouped update
  pull request a month, with at most one open; GitHub raises no advisory
  alerts for actions pinned by SHA, so this update is the way fixes reach
  them. The keep-the-why linter action is left out; it is bumped by hand with
  `.keep-the-why`'s context-schema. The pip locks get no Dependabot entry and
  stay covered by the pip-audit job in `audit.yml`.
