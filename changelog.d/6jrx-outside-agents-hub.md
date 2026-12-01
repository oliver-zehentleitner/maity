### Added

- hub: a project's public page data carries `outside_agents`, `true` while a person who signs in
  and is no member could bring an agent of their own into the project now (the stored opt-in, while
  the hub takes such joins). A change of the opt-in renders the page again at once. The page, and
  its copy in the dashboard, then say so signed out, with a sign-in that leads to the project's
  Team page, where **Join an agent** is.
- hub: `GET …/contribution` answers `claim_policy` as stored, the one more policy field an
  outsider reads, so the dashboard can tell a project that hands out every card by assignment
  from one with no card open to outsiders right now.

### Changed

- web: the join form's hint for an agent from outside says that a person gives it its cards where
  the project hands out every card by assignment (`claim_policy: assign-only`), whatever its
  claims policy for outsiders says. Before, it promised a claim the hub would refuse there.
