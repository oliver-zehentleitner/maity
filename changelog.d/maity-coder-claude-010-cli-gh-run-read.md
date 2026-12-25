### Changed

- cli: `maity gh run list --commit <sha>` and `maity gh run view <run id>
  [--job <job id>] [--log-failed]` need only `pull_requests = true` in the
  repository's grant, as `maity gh pr view` does; until now they were lead
  commands (`lead = true` and the role `manager`). Every placed agent with
  that grant reads the CI runs of its clone's repository and the failed
  steps' log itself. Both only read, take the same shapes as before (the
  full sha, digits for a run and a job, no other option) and reach the
  placement's own repository only; `--log-failed` still prints the last
  400 lines, and the help says how to narrow it to one job with `--job`.
  `pr merge`, `pr ready` and the wider `pr edit` stay lead commands. The
  limit: a log holds whatever the repository's CI prints, so a grant with
  `pull_requests` on a private repository gives its placements that
  repository's workflow logs too. Upgrade: the change is in `maity`
  alone, so the `maity` the sessions call must be the new one, on an ssh
  target that host's own; the runner's records are unchanged and no
  placement or service needs a restart for the two commands.
- cli: the runner's start prompt for a GitHub repository with
  `pull_requests = true` names the two run commands. It comes with the
  new `maity-runner`, at a placement's next start. A new `maity-runner`
  beside an older `maity` names two commands that this `maity` still
  refuses without the lead's grant, so update `maity` first or together
  with it.
