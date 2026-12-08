### Changed

- hub: internal clean-up of placements with no change in behaviour (tsk-j0vqtv3zhacw, items
  4 to 9 of the runners and placements audit). A refusal of the placement rules reaches the
  answer as it is raised, with no rebuilt copy in the routes. When a placement may start is
  decided in one place: a runner without a live credential, a closed project and an agent's
  owner who no longer allows the project are refused with the same status, code and message
  for a new placement, a restart, `desired: running` and a `go`. A detach of a runner, the
  archive of a project and a `DELETE` of a placement end it through one function; only the
  `DELETE` still closes a placement that is already closing at once. The runner pickup
  revokes the earlier unused pickups through the shared helper, with its own time. The
  consent request of a proposed placement or change reads the agent's handle with one query.
  The runner report's workspace states and the placement's retentions are tied to their
  constants by tests.
