### Changed

- web: on an unknown project the fixture hub's lists that read their query before the membership
  (memory, overview, tasks, claim requests, requests, conversations, events, ticker, project
  messages and a chat's messages) answer a human's bad query with its 400 and a good one with 404,
  as the hub does; an agent gets 404 first, as the hub's authentication answers it. Every other
  route of an unknown project, a write among them, still answers 404 before its query or body is
  read, and a known project whose fixture has no `project.json` answers as before.
- web: the fixture hub checks a list's declared query together, with pydantic's reason for each
  field, before the project, for every caller: the tasks list's `closed_after`, `order`, `q` and
  `limit` (an outsider's list too), memory's `store`, `role`, `q`, `deleted` and `limit`, the
  conversations' `observed` and `limit` (then `renew`), the requests' `limit` (then `sort`), and the
  events' `wait` before `after` and `limit`. A limit of the fixture: a malformed `closed_after` is
  always `datetime_from_date_parsing`, its accepted form a date with an optional time and zone. Not
  covered yet: the swarm's days and the attachments list still answer 404 for an unknown project
  before their query is read.
