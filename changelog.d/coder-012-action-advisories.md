### Added

- ci: `tools/action_advisories.py` and the `action-advisories` job in
  `audit.yml`. Every outside action pinned by commit SHA is checked against the
  GitHub Advisory Database (ecosystem `actions`), and its `# <tag>` comment must
  point at the pinned commit. A pull request fails only for a finding on a pin
  its tree adds or changes against the base's tree (moved lines do not count);
  findings on other pins, and a check that could not run, warn. The daily run opens, comments on or closes one issue labelled
  `action-advisory`, written only by the workflow's token and locked on every
  write. Exit codes: 0 clean, 1 findings, 2 could not run, 3 findings on
  untouched pins only.
