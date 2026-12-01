### Changed

- hub: the served runner lines name the runner's own package after the
  package split: an enrollment's `pair_line` is
  `maity-runner pair <url> --code <code>`, a placement's `logs_hint`
  `maity-runner logs <id>` (docs/api.md §13, §15.2, §15.5).
- web: the Pair a runner dialog installs both packages, one pipx call each
  (`pipx install maity-runner && pipx install maity`, the service way
  `sudo pipx install --global maity-runner && sudo pipx install --global maity`) and names
  `maity-runner` for install, pair, check, serve and stop-all, in all ten
  languages.
