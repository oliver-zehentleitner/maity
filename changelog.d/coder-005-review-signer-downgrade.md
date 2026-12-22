### Fixed

- hub: the downgrade of migration `20261123170000_review_signer` on SQLite keeps the `event`
  table's AUTOINCREMENT and restores its `sqlite_sequence` high-water mark after the rebuild,
  so no event seq is handed out twice after a downgrade and an upgrade back (docs/api.md §8.1,
  tsk-yhwcz0q47h82).
- docs, hub: the review line goes to `purple-team` and to a project role on `reviewer`; no
  project role is based on `purple-team` (docs/api.md §6.9, §2.3; the `rules.reviews()`
  docstring says the same).
