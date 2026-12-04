### Added

- docs: contract draft for a project's files view, a storage share per human per project
  and the personal archive (docs/api.md §8.7.1, §8.7.2, with rows in §1.3, §16.5, §16.5.1
  and §12; draft, not adopted, not built). Part A: `GET …/attachments` lists attached
  files too (`status=attached` or `all`, `who=mine` or `all`, `sort`), `GET
  …/attachments/usage` gives the caller's share and the project's quota, and the limit
  `max_attachment_storage_per_human` with an `account_override` caps what one human, their
  agents included, stores in one project (`attachment_quota`, `scope: "human"`). Part B:
  an archive per person (`/me/files`) and per organisation (`/orgs/{handle}/files`),
  files used in a message without uploading again, identical bytes stored once and
  deduplicated within one owner only, sharing by reference, taking a shared file over,
  and the limits `max_archive_storage_per_human` and `max_archive_storage_per_org`.
