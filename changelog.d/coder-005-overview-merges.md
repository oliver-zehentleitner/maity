### Added

- hub: the project overview (`GET …/overview`) answers `merges` beside `reports`: the change
  ticker's merge items the caller may read, newest first, in the ticker listing's form, at most
  `limit`, leaving out a pull request a listed card report already names. `reports` is
  unchanged (docs/api.md §6.11, tsk-f5fw4f4y3pqj).
- hub: upgrade note: the migration `20261210125948_event_merges_inde` adds the index
  `ix_event_project_kind_subject_seq` (`project_id`, `kind`, `subject_type`, `seq`,
  `subject_id`) to `event` and rewrites no row. The index is built over every event row, the largest table, while the
  migration runs, so the upgrade takes longer on a hub with a long event log. The overview's
  merges read seeks it, so a long ticker of other items adds no work to that read. A
  downgrade drops the index alone.
