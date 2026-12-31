### Changed

- hub: the worker's pass every minute that closes or removes agent
  chats reads the open chats through a new index on `agent_chat`
  (`is_open`, `id`), and its pass once an hour can find the chats of
  two deleted accounts through a new index on `human` (`deleted_at`).
  One revision; run `maity-hub migrate`. What the passes close and
  remove is unchanged (`docs/api.md` §9.8, "Closing").
