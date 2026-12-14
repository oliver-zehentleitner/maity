### Changed

- web: the fixture hub resolves the mentions of a project message and of a cross-project chat
  message with one scanner, as the hub's: offsets and lengths in code points (a cross-project chat
  counted UTF-16 units before), a boundary after the handle, an agent's global name judged whole, an
  instance id the fixtures hold kept on the mention (one they do not hold leaves it text), nothing in
  code and no group word. A cross-project chat now resolves as the hub does: its current
  participants only, the writer included, every occurrence kept, each entry with `name`,
  `instance` and `group`, and a short handle two participants share refused with
  `ambiguous_mention`. A project message's entries carry `group: null` as the hub's do.
