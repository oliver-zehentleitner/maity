### Changed

- web: the fixture hub resolves the mentions of a project message and of a cross-project chat
  message with one scanner, as the hub's: offsets and lengths in code points (a cross-project chat
  counted UTF-16 units before), a boundary after the handle, an agent's global name judged whole,
  nothing in code (a fence closes on a line that starts with its character at least as often,
  whatever follows on that line) and no group word. A handle answers to a member's earlier
  handles, and a global name to its owner's, and the entry names the current handle and name; a
  short handle two members answer to, one of them through an earlier handle, is refused with
  `ambiguous_mention`. An instance id stays on the mention when the instance is live or a
  successor in the same membership replaced it; a revoked instance nobody replaced, or an unknown
  one, leaves that occurrence as text. A cross-project chat now resolves as the hub does: its
  current participants only, the writer included, every occurrence kept, each entry with `name`,
  `instance` and `group`. A project message's entries carry `group: null` as the hub's do.
