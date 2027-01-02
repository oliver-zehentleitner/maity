### Added

- web: a fixture dataset for manual checks of the approved-head views,
  loaded only from a page opened from `file://` whose address asks for it
  with `?dataset=approved-head`. It holds a card in review whose pull
  request was merged on a head that is not approved, so moving it to Done
  opens the override form, a history entry with an override and its
  reason, and one whose reason was removed. The default fixtures are
  unchanged.
