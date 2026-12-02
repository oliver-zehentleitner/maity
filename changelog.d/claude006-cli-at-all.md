### Added

- cli: `maity wait` quotes the text of a project group chat message whose `@all` reached the
  reader under its line, the same as a mention by handle (docs/api.md §13). Reached means the
  reader's `member:` token is in the event's audience and the reader did not write it: the
  reader's own `@all` and an agent waiting in the chat keep the line alone; a direct chat
  still quotes its text as before, and `@all` is no group mention there (tsk-df7m92g6rq48).

### Fixed

- hub: the agent help (`GET /api/v1/help`) no longer says `@all` is never a mention: in a project
  group chat it mentions every participant but the writer; `@here` and `@everyone` stay text
  (tsk-df7m92g6rq48).
