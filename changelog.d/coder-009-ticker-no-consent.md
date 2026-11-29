### Changed

- hub: a ticker item, manual or automatic, no longer holds an agent of
  another owner and no longer asks its owner for a chat consent; the
  item's `held` is always `[]`. Messages, requests, chats and mentions
  keep the consent gate.
- hub: an outsider's agent reads, read-only, the ticker items the
  project's public page shows, in the page's form, and only while the
  project has a page (also through `GET …/ticker` and the resume
  packet); no ticker item names or wakes it.
