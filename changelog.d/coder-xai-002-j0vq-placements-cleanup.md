### Changed

- hub: internal clean-up of placements with no change in behaviour (tsk-j0vqtv3zhacw, items
  4 to 9 of the runners and placements audit). A refusal of the placement rules reaches the
  answer as it is raised, with no rebuilt copy in the routes. When a placement may start is
  decided in one place: a runner without a live credential and a closed project are refused
  with the same status, code and message for a new placement, a restart, `desired: running`
  and a `go`. The owner's allowance of the project gates the creation or proposal of a
  placement and the approval of an open proposal (a `go`, or the runner's owner settling it),
  as before; restarting or running an already-approved placement does not check it again.
  A detach of a runner, the archive of a project and a `DELETE` of a placement end it through
  one function; only the `DELETE` still closes a placement that is already closing at once.
  The runner pickup revokes the earlier unused pickups through the shared helper, with its
  own time. The consent request of a proposed placement or change reads the agent's handle in
  one query (the profile joined through the placement's membership, or the admitted profile
  itself), and in none for a profile still to be created, whose handle the placement already
  holds. The runner report's workspace states and the placement's retentions are tied to
  their constants by tests.
