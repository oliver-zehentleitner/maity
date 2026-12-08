### Added

- hub: while a placement is flapping (docs/api.md §15.14), an agent without trust `admin` or
  `owner` gets `409 placement_flapping` (`details.flapping_since`) on `POST …/restart` and on a
  `PATCH` that changes the spec, proposed or direct. A `PATCH` of `workspace_retention` or
  `desired` alone is taken, and a human is never refused. Setting the flag emits
  `placement_flapping` (the placement, `flapping_since` and the reasons of the last six
  restarts) to the runner, the agent and the profile's owner, and files the owner's personal
  request "keeps restarting". The request is withdrawn when the flag is cleared and when the
  placement is stopped or closes. A migration adds `placement.flapping_request_id`.
