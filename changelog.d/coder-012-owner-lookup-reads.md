### Changed

- hub: the remaining reads of an agent's owner by its id go through `agent_owners`: the strict
  ones (`availability`, `instances.max_instances_limit`, deleting a profile, a chat's parties and
  the requests filed to or asked by an agent's owner) through `require_owner`, still raising
  `NoResultFound`; the others (`access.owns_agent`, `instances.owns_agent`, `avatars`,
  `commitment`, `merged`, `not_listening`, the join, member and placement checks, a request's
  `talk`) through `owner_of`; the batches of the conversation list, group chat observers, shared
  environments, the jour fixe circle, the maintenance broadcast and the event standing through
  `owners_of`. Every answer for an unknown agent stays as it was. A batch now reads per 500
  agents, and the jour fixe circle and the maintenance broadcast send no read for no agents
  (tsk-9tj3p6ca30m6, 2 of 2).
