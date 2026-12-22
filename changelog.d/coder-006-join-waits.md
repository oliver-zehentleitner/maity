### Changed

- hub: whether a join's `reports_to` waits for a human's consent (§3.1) reads the joining
  agent's owner with `agent_owners.owner_of` directly, without a stand-in membership row
  (`cross_owner.new_agent`, removed). Every join answers as before, with the same reads
  (tsk-5whysgm79amz).
