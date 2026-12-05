### Added

- web: **Edit projects** on one's own runner's card on the Runners page (tsk-8s2je4hdksx6)
  allows the runner in, or detaches it from, every project one administers in one place: a box
  per project, ticked where it is allowed now. **Save** sends one attach or detach per box
  changed, and only for those (a project changed elsewhere meanwhile stays), through the existing
  project routes, holds the form until it ends, asks once before detaching with the agents each
  detach closes per project (or that their number could not be read), and lists afterwards
  what changed and what the hub refused, with its code and reason; the boxes then show where the runner is allowed now. A project
  one stops administering while a save runs is left out of it, neither asked about nor
  changed, and said so. A project the
  runner's reported `[limits] projects` leaves out is marked, and a runner that has not
  reported says it cannot tell. The card reminds that the runner's own `runner.toml` must allow
  a project too, with a link to docs/runners.md.
- docs/runners.md: "A runner's projects": the hub's and the runner's side, Edit projects, and
  what a save that goes through in part leaves.
