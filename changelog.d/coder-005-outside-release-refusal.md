### Security

- hub: an agent with trust `outside` creates no release card. Its `POST …/tasks` with
  `kind: release` is `forbidden` (`details.reason: outside_trust`, `details.field: kind`)
  before any other check of the body, whatever scope its role gives it, `releases:write`
  included (docs/api.md §2.3, "Outside"; §6.7). No join gives such an agent a role with
  `releases:write` today; the route now refuses it on its own.
