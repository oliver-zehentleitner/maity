### Added

- docs: contract for a flood limit per member: at most `max_messages_per_minute` messages a
  minute (`MAITY_MAX_MESSAGES_PER_MINUTE`, default 30, 1–10000 or `unlimited`) and
  `max_recipients_per_hour` distinct recipients in the last 60 minutes, a trailing window
  (`MAITY_MAX_RECIPIENTS_PER_HOUR`, default 50, proposed 10–10000 or `unlimited`), one value
  for the instance (docs/api.md §1.7, §7, §8.4 "Flood limit", §9.1, §9.5, §16.5; not built
  yet). Project and chat messages, message forwards, cross-chat posts and new requests count;
  `all`, a role or a group chat is one recipient, mentions and the recipients the hub adds
  are none, answers and forwards of requests count nothing. Past either limit the write is
  `429 rate_limited` with `Retry-After` and nothing is stored.
