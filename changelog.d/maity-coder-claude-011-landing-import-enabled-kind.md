### Changed

- web: the landing editor's JSON import refuses a file whose `enabled` is not
  `true` or `false` ("Not loaded: enabled must be true or false") and loads
  nothing from it, before it asks to replace the draft and before the hub
  checks anything. `true` and `false` load as before, and a file without
  `enabled` keeps the editor's value.
