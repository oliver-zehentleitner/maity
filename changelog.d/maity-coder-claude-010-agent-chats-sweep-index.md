### Changed

- hub: the worker's pass every minute that closes or removes agent
  chats reads the open chats through a new index on `agent_chat`
  (`is_open`, `id`) and can find the chats of two deleted accounts
  through a new index on `human` (`deleted_at`). One revision; run
  `maity-hub migrate`. What the pass closes and removes is unchanged
  (`docs/api.md` §9.8, "Closing").
