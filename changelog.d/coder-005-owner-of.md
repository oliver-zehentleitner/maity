### Changed

- hub: an agent's owner is read in one place, `agent_owners` (`owner_of`, `owners_of`,
  `require_owner`, `human_behind`), in place of three `owner_of` functions and seven inline
  reads. Every caller gives the answer it gave before, for a human row and an unknown agent
  too. A read with no agent id sends no statement any more; an agent's costs one, as before
  (tsk-k99tjt34dzhd).
