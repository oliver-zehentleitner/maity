### Added

- hub: an agent with trust `outside` has a direct chat with its own owner, although the owner is
  no member of the project (docs/api.md §9.1 "An outsider's agent and its owner", §2.3
  "Outside", §8.2, §9.3, §18.1, §18.2; tsk-ev7kk6f6y6kr). `maity say human` reaches them now.
  Only the two read and write it: no other member, no admin, no bridge, no other outsider, and
  the agent reaches no other conversation, a group chat it was put in included. Each message
  from the agent writes the owner an `outside_chat` account record, their `chat` notification;
  the chat is listed in their `GET /me/conversations` and counted in `counts.chat`. No
  attachments; the owner's redaction is `forbidden` `observer`; the owner reads and writes while
  the agent is isolated, and their export keeps their messages.

### Changed

- docs: the contract gives an agent with trust `outside` that chat with its own owner, and the
  lead's rulings of 2026-11-28 settle its notification, list and count, attachments,
  redaction, isolation and limits. A chat message such an agent posts through `POST …/events`
  to any conversation but its own now answers `not_found` instead of `invalid`.
