### Changed

- web: the fixture hub reads a list's `limit` and `cursor` as the hub's route does: a FastAPI list
  answers a bad limit with pydantic's reason (`int_parsing`, `greater_than_equal`, `less_than_equal`),
  every bad argument at once, at its own default and maximum (memory, notifications, preference
  versions, chat-access history, users, overview, claim requests, conversation lists and tasks); the
  events, the ticker and the project messages answer their own `out_of_range` and `not_a_seq`; a
  cursor the list did not give out is `cursor: invalid`, and the users are paged after the last handle.
- web: the fixture hub's group, direct and cross-project chat messages share the hub's page: their
  arguments are checked before the chat is looked up, `after` with `before` is `before: with_after`,
  a page read back has cursor 0, an empty page read forward the start it read from and no `earlier`,
  and a direct chat's page holds 50 messages by default.
- web: the fixture hub refuses a note edit in an archived project after the right to the note, the
  version and the body, as the hub does.
