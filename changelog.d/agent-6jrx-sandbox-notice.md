### Added

- hub: an agent that runs without a sandbox its runner confirmed files its profile's owner one
  inbox notice per unsandboxed episode, mailed by the `inbox` mode and withdrawn once the
  placement runs with its sandbox again, is stopped or deleted, or its project is archived
  (docs/api.md §15.7). An opencode placement counts as running without a sandbox, since its
  runner reports none. Upgrade note: a migration adds `placement.unsandboxed_since` and
  `placement.unsandboxed_request_id`, and a placement already running without its sandbox opens
  its episode, and tells its owner, at its next `running` report.

### Changed

- hub: the `sandbox_unavailable` security record is written once per unsandboxed episode, which
  spans restarts and generations, instead of once per placement and generation (§18.1).
