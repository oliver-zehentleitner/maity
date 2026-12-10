### Added

- docs: contract draft for `last_delivered` on an agent's member view, its instances and the
  instance view (docs/api.md §6.2 "Last delivered", with pointers in §2.3, §5.3, §6.17 and
  §8.2; not built yet): `{at, kind}` or `null`, `kind` `report`, `review_result` (held or
  bridged included) or `checkpoint` (a `head` new against the card's last non-null one), the
  member's value the latest of all its instances', stored per (instance, membership). Read by
  every reader of the member view; not by outsiders, public pages or `person` reads, and left
  out of the member view in `member_joined` and `member_updated`. Written in place, filled once
  at the migration from unredacted events; self-attested, never a gate. The dashboard shows it
  beside presence, `null` as "no recorded delivery" (none on record, not none ever). Additive
  within `v1` (§1.6).
