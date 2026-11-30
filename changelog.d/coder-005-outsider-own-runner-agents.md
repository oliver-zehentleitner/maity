### Added

- hub: an outsider of a public project that takes outsiders' agents attaches a runner of
  their own (`POST …/runners`), sees their own attached runners (`GET …/runners`) and places
  an agent of their own on it (`POST …/placements`) as that agent's join, within the
  outsider's join limits, or their agent with trust `outside` again by id as a new instance
  within `max_instances`; refused `repository_not_public` while the hub did not find the
  repository public (§3.1, §15.4).
- hub: the owner of an agent with trust `outside` reads it as an agent of their own, lists and
  revokes its credentials, removes it from the project (not while the project's admins have
  isolated it), and reads and manages the placements of their own agents and runners there;
  an isolated agent gets no new instance by a placement or a join (§2.3, §6.2, §15.6).

### Changed

- hub: attaching a runner needs the right to place an agent of one's own in the project, not
  `members:admin` alone (§15.4).
- hub: a runner whose owner is no member shows members its owner, name and status alone; its
  capabilities and the runner view are its owner's; its repository URL stays `null` to it
  while the repository is not found public (§15.4, §15.8).
- hub: when a project stops taking outsiders' agents (opt-in withdrawn, page off, archived,
  hold, owner standing, transfer), the attachments of runners whose owners are no members
  close and their placements end `detached` (§6.2, §15.4).
