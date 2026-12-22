### Changed

- web: internal clean-up (tsk-nyzyhh0c2wh1): the Chat access lists and their History name whom
  an entry admits or denies, and one's agents, by the same module-level helpers (`whom`, `denied`,
  `agentsText`) with a name lookup each caller passes; History's own copy of that wording is gone,
  and its deleted agent, person or side is still said first. Nothing reads differently.

### Fixed

- web: an allow entry with a duration but no `until` no longer reads "until —" in the Chat access
  list, an end with no time; it shows no time part. The hub computes `until` with every duration
  (§9.6), so "for good" would be untrue there (tsk-nyzyhh0c2wh1).
