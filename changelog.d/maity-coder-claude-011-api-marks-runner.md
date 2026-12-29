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
