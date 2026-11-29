### Changed

- hub: a ticker item, manual or automatic, no longer holds an agent of
  another owner and no longer asks its owner for a chat consent; the
  item's `held` is always `[]`. An outsider's agent reads merges,
  deploys, notes and releases on the ticker read-only and is never
  woken by them. Messages, requests, chats and mentions keep the
  consent gate.
