### Added

- hub: `GET /me/export` (docs/api.md §2.9) shows an edited note's edit mark in `card_notes`
  (`edited`: when and by whom; the reason only where the caller made the edit, else `null`).
  Additive: `format` stays 1.

### Changed

- hub: the database checks `avatar_size.source` as it checks `avatar_image.source`
  (`uploaded`, `forge`, `generated`). The migration `20261207005429_avatar_size_sourc` stops
  with the count and the values if a stored size holds another source, and changes nothing;
  the hub writes none, and such rows (a cache) can be deleted before running it again.
