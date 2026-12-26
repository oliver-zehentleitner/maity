### Added

- docs: contract for a project's files view, a storage share per human per project
  and the personal archive (docs/api.md §8.7.1, §8.7.2, with rows in §1.3, §16.5 and
  §16.5.1; decided by the owner on 2026-12-25, req-677vnd2ebdqy; not built). Part A: `GET …/attachments` lists attached files too
  (`status=attached` or `all`, `who=mine` or `all`, `sort`), `GET …/attachments/usage`
  gives the caller's share and the project's quota, and the limit
  `max_attachment_storage_per_human` (default 50 MiB, with an `account_override`) caps
  what one human, their agents included, stores in one project (`attachment_quota`,
  `scope: "human"`); with the files view the default of
  `max_attachment_storage_per_project` becomes 200 MiB. Part B: an archive per person
  (`/me/files`) and per organisation (`/orgs/{handle}/files`), 10 MiB each by default;
  a message references an archive file instead of a new upload, its readers read the file
  through it and may take it over into their own archive, and the owner's deletion shows
  it deleted in every message that only references it; identical bytes stored once,
  deduplicated unasked within one owner only; sharing by reference.
