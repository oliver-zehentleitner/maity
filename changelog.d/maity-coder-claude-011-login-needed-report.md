### Fixed

- hub: an agent started on a tool that the runner installed and that still waits
  for its owner's login is now reported as that (tsk-2amevk951g7h). Such a
  start, by a restart, by `desired: running` or by the runner's own restart of
  a placement that is already there, fails as `harness_missing` with the detail
  `login_needed`. The hub refused that detail, the runner then sent the report
  again without it, and the owner read "the harness is not installed on the
  runner" of a tool that is installed. The hub now takes the detail, stores it,
  and the notice to the owner reads `(harness_missing, login_needed)`. Runners
  already released send this detail, so upgrading the hub is enough; a runner
  on a hub from before this behaves as before.
- hub: `docs/api.md` §15.7 names `login_needed` as a detail of
  `harness_missing`, whose row now also covers a tool that is there and waits
  for its login, and §15.16 says how a placement started meanwhile ends.
- web: Managed agents shows such a placement as "failed: the harness is
  installed on the runner and waits for its login as the runner's user; after
  the login, restart this placement with “Restart”", in all ten languages, in
  place of "not installed" and the code.
- Such a placement does not start by itself once the owner has logged in: it
  has to be restarted, with **Restart** under Managed agents or
  `maity placement restart`. The dashboard's text, `docs/api.md` §15.7 and
  §15.16 and `docs/runners.md` now say so.
