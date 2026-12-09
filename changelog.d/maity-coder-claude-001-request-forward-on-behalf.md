### Added

- cli: `maity request forward --on-behalf-of MEMBER` (id or handle), as on `maity answer`: a
  proxy relays its owner's forward, sent as `on_behalf_of` in the body of
  `POST …/requests/{id}/forward` only when given, so every other forward sends the same body
  as before. The hub's refusals (`proxy_relays_only`, `proxy_only`, `not_a_member`,
  `not_an_owner`) are printed as they come, as for `answer` (docs/api.md §13;
  tsk-rxrvtfrdyrdc).
