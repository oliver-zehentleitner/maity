### Fixed

- docs: the status marks of `docs/api.md` §15 (runners) were read against
  the code. §15.3 no longer says that the runner does not report
  `login_needed` for a harness tool that waits for its owner's login: it
  does. Every other mark in §15.3 to §15.15 still holds and stays.
- docs: the status marks of `docs/api.md` §5 (me, resume, sessions) and §6
  (projects, members, tasks, releases) were read against the code. §6.24
  no longer says that the rule against a handle in the shape of a
  person's or an agent's id is not built: it is. §6.30 no longer lists
  the outsiders' review and test roles and the block as not built; of the
  outsiders' routes only the own quota is missing. Every other mark in
  §5 and §6 still holds and stays.
- docs: the status marks in the other sections of `docs/api.md` were read
  against the code: §1 to §4, §7, §8, §9 (without §9.6 and §9.8), §10,
  §11 (without §11.9), the endpoint index (§12) and the CLI mapping
  (§13). The opening of §11 no longer says that the forge write
  credentials of §11.8 are not built: the hub stores them, and only the
  handing to a runner is missing. Every other mark there still holds and
  stays.
- docs: `docs/api.md` now marks as not built the places that read as
  built and are not: usage (§15.15) with its rows in §6.17, §12, §13,
  §15.5, §15.7 and §15.8; a profile's `health` in §6.3; `claim_limit` in
  §6.5; `maity chat` printing verdicts in §9.7; `maity claim` and
  `maity takeover` on a review leg in §13; and in §16.5 what
  `max_projects_per_instance` gates and the reads of an instance in
  several projects.
- docs: `docs/api.md` marks the remaining such places: usage where §1.3,
  §1.5, §15.1 and §15.8 name it; the owner's `agent_health` in §5 and in
  the settings of §15.14, which are built in part (the defaults are
  served with every placement); and the dashboard's part of §6.36, built
  in part (`outside_roles`, `own_approvals` and `own_agents` have their
  controls, the Management tab and the `review_*` fields have none).
