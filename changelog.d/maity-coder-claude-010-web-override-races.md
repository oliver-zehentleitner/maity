### Fixed

- web: in the form that closes a card past the approved-head rule, Cancel
  is disabled while the reason is sent, as Close anyway is. A card's panel
  closed and opened again meanwhile reads its history again once the move
  is made, so the override stands there at once.
- web: a board left for another view while one of its writes was out (a
  move, an assignment, a place, a claim request's answer, the override) no
  longer reads its cards again when the hub answers.
