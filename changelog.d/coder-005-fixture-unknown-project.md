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
  events' `wait` before `after` and `limit`. `closed_after` is a whole datetime: its year from 1,
  its date in the calendar, its time on the clock and its zone's offset in range; a well-formed but
  impossible one is `datetime_parsing`, a value that is not datetime-shaped
  `datetime_from_date_parsing`. `observed` and `deleted` filter on the bool they name (`TRUE`,
  `yes`, `on` and `1` are true, as pydantic reads them). A limit of the fixture: it accepts only the
  canonical form `YYYY-MM-DD[THH:MM[:SS[.fff]]][Z|±HH:MM]`, pydantic accepts more spellings; year 0
  as `datetime_parsing` is confirmed on the hub, the reasons for the other impossible values are
  inferred. Not
  covered yet: the swarm's days and the attachments list still answer 404 for an unknown project
  before their query is read.
