### Changed

- hub: "the caller owns this agent profile" is one function, `agent_owners.owns`, used by an
  outsider's join (`takes_over` and the named agent), `instances.owns_agent`, the jour fixe
  owner circle and the outsider owner's check in `routes/members` (its trust and bridge checks
  kept before it). `routes/projects` checks its three integer policy fields with one helper,
  and `own_agents` uses the project row the policy change already read. Every answer and error
  code stays as it was (tsk-63b6qqk1q9vb).
