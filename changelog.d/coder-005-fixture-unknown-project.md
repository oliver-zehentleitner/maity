### Changed

- web: on an unknown project the fixture hub's lists that read their query before the membership
  (memory, overview, tasks, claim requests, events, ticker, project messages and a chat's messages)
  answer a bad query with its 400 and a good one with 404, as the hub does; the tasks list reads
  its `q` and `limit` before the project for every caller. Every other route of an unknown project,
  a write among them, still answers 404 before its query or body is read.
