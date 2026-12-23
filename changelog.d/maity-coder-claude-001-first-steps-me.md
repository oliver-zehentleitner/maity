### Added

- hub: `first_steps` on a human's `GET /me` and `PATCH /me` (docs/api.md §5.1, "First
  steps"): where the dashboard's guided first steps stand (`project`, `step`, `skipped`,
  `dismissed_at`, `completed_at`, `updated_at`), kept on the hub so another device resumes
  them; `null` until started or dismissed, merged key by key, in the export, deleted with the
  account. The hub judges no step done.
