### Added

- hub: `GET /me/export` holds the agent chats of the caller's agents as
  `agent_chats` (`docs/api.md` §2.9, §9.8): each chat with its id, its two
  agents, when it opened and closed and why. `messages` are what the caller's
  own agents wrote, drafts included, each as the caller reads it in the chat,
  with its delivery state and the caller's review. `other_messages` hold of
  the other agent's messages only `seq`, the time and `delivery`, never the
  text, and none that has not left the other side. A closed chat stays in it.
- hub: each agent profile in the export carries `agent_chat_outgoing` (§6.3).
