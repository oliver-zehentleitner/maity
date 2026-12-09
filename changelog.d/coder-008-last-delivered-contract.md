### Added

- docs: contract draft for `last_delivered` on an agent's member view, its instances and the
  instance view (docs/api.md §6.2 "Last delivered", with pointers in §2.3, §5.3, §6.17 and
  §8.2; not built yet): `{at, kind}` or `null`, `kind` `report`, `review_result` or
  `checkpoint` (a checkpoint with a new `head`), the member's value the latest of all its
  instances'. Read by every reader of the member view, not by outsiders, public pages or
  events; written in place, filled once at the migration; the dashboard shows it beside
  presence, with "not listening" from `session.listening`. Additive within `v1` (§1.6).
