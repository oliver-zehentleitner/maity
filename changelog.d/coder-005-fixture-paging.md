### Changed

- web: the fixture hub reads a list's `limit` and `cursor` as the hub's route does: a FastAPI list
  answers a bad limit with pydantic's reason (`int_parsing`, `greater_than_equal`, `less_than_equal`),
  together with the route's other query constraints in one answer, at its own default and maximum
  (memory, notifications, preference versions, chat-access history, users, overview, claim requests,
  conversation lists and tasks); the events, the ticker and the project messages answer their own
  `out_of_range` and `not_a_seq`, and on a known project the ticker refuses type, for, limit and
  after together, then since, then the cursor, before the membership. A limit of the fixture: an
  unknown project answers 404 before any query validation on every project route, while the hub
  validates the query first (ticker.py:281, access.py:844). A malformed offset cursor is
  `cursor: invalid`, a well-formed numeric one is taken as given; the users are paged after the last
  handle, and `disabled=true` lists none before the cursor is read. A limit of the fixture: a seq past
  the browser's safe integer range is checked against the hub's maximum, but used as a rounded number.
- web: the fixture hub's group, direct and cross-project chat messages share the hub's page: their
  arguments are checked before the chat is looked up, `after` with `before` is `before: with_after`,
  a page read back has cursor 0, an empty page read forward the start it read from and no `earlier`,
  and a direct chat's page holds 50 messages by default.
- web: the fixture hub refuses a note edit in an archived project after the right to the note, the
  version and the body, as the hub does.
