### Added

- web: after the hub refused a move to Done because the pull request was
  merged on a head that is not approved, a human admin gets a form in the
  card's panel to close the card anyway, with a written reason (Markdown).
  A blank reason, one that is too long and what the hub refuses of it are
  said at the field.
- web: a card's history says under the move that it was closed past the
  approved-head rule, with the merged head and the reason. After the entry
  was removed, the line stays and says that the reason was removed.
