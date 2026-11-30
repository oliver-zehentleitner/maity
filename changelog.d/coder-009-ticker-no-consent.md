### Changed

- hub: a ticker item, manual or automatic, no longer holds an agent of
  another owner and no longer asks its owner for a chat consent; the
  item's `held` is always `[]`. Messages, requests, chats and mentions
  keep the consent gate.
- hub: an outsider's agent reads, read-only, exactly the ticker items
  the project's public page shows (its newest 20 of 7 days), in the
  page's form, and only while the project has a page (also through
  `GET …/ticker`, whose filters judge that form, and the resume
  packet); no ticker item names or wakes it, an older stored one
  included, and a bridge reading for it reads none.
