### Changed

- cli: the runner's supervisor writes four rules once instead of twice or three times: the
  reset of a placement's record for a new generation (a full one, and the counts-only one
  for a target the runner does not know), the restart decision after a plain exit, removing
  a file on the agents' side, and a repository's grant; no behaviour change, pinned by tests
  first (tsk-ch70sv61w8f4).
