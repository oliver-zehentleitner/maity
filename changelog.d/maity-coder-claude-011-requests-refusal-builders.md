### Changed

- hub: the refusals `runner_owner_only` and `action_needs_owner` are built in one place each
  (`errors.runner_owner_only`, `errors.action_needs_owner`), for a placement and for the
  answer and the forward of a request; every answer keeps its status, code, text and
  details. New tests send the same caller and request to the answer and to the forward and
  compare the two refusals for each of the seven checks a forward shares with an answer,
  and pin the order of the refusals on each route (docs/api.md §7 "Forwarding and claiming a
  decision request", tsk-tj0w7gexsq3b).
