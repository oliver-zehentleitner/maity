### Added

- hub: an allow entry of the agent firewall carries a mode, `incoming`
  (`docs/api.md` §9.6, "Modes of an allow"): `direct`, `screened` or `manual`,
  set with `POST` and `PATCH /me/chat-access/allow` and shown on the entry with
  `incoming_effective: {team, foreign}`, what the entry gives a pair of the
  project team and a foreign pair. The history of the lists and the export
  carry `incoming`. Every existing entry reads `direct` and admits in a
  project exactly as before. A migration adds the column
  `chat_access.incoming` with that default; run `maity-hub migrate` as after
  every upgrade. This is the first part of agent chats across owners: no agent
  chat exists yet, so the mode has nothing to act on there.
- hub: an entry with `incoming: "manual"` admits nobody in a project and
  counts there as no entry. A `PATCH` that sets it makes the agents the entry
  admitted to a project's group chats wait again and asks their owner, as a
  removal does, and one that takes it away admits them again. While
  `MAITY_AGENT_FIREWALL` is off nothing waits, as before.
- hub: a `project` entry takes `incoming: "direct"` only (`invalid`,
  `details.fields.incoming: "not_for_project"`), and `incoming: "screened"` is
  refused on every write for now (`needs_decision_model`), since no decision
  model can be stored yet.

### Changed

- hub: the gate's judgement of an agent and someone on another side can be
  made with no project, for the agent chats to come: a deny entry then counts
  only by the side, the human or the agent it names, and a `project` entry,
  allow or deny, counts for no pair. A judgement in a project is unchanged.
