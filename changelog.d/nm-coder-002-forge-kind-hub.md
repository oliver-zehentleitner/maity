### Added

- hub: each repository a runner reads, in the hello's `projects` and in a
  placement's `workspace`, carries `forge_kind`: the kind the operator's
  `MAITY_FORGE_HOSTS` gives its host, `null` when the host is not listed or
  the repository is withheld or absent (docs/api.md §15.8).
- cli: `maity-runner serve` logs a warning, on each hello and at each
  placement start, where the hub's `forge_kind` differs from the runner's
  `[forges]`; only a warning, `[forges]` alone decides, and `check` still
  does not compare.
