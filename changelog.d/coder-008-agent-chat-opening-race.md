### Fixed

- hub: an agent chat opened at the moment the other owner writes a deny entry
  that covers the pair no longer stays open under it: the opening answers
  `not_found` and writes nothing, or, when the deny comes after it, the chat
  closes with `declined`. When the other owner writes an allow entry for the
  pair at that moment, their agent is admitted at once and no request is filed.
