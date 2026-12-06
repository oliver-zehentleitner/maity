### Fixed

- hub: bridged reads follow the served agent's rights without what `owner` and `admin` add,
  as bridged calls already did: a bridge reading for an agent with trust `owner` or `admin`
  (`Maity-For` or `for`) reads on the event list, one event by `seq`, a long poll, the
  project's messages, a message's attachment and the ticker only what that agent reads as
  a member (docs/api.md §2.3, tsk-yb0fm5zwe5d8).
