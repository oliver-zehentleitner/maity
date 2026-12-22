### Changed

- hub: internal clean-up with no change in behaviour (tsk-kj17zr6m1mv2): the contract reads
  and the issue import share one forge reader check and one answer to a refused or
  unanswered forge read (`forge_reads`); `contract_text.read` and `read_whole` share the
  head and file reads; the members PATCH resolves the owner-or-member caller once for the
  team rules and dormancy; the instance views, the team wake and the round robin read the
  live sessions and who listens through one helper, and the round robin's "online" is the
  §5.3 presence ladder's.

### Fixed

- hub: the consent request a manager's pause or lead change files names the member and the
  manager by handle, not by member id, as does the asker in an admin agent's member-change
  request; a member without a handle is named by its member id.
