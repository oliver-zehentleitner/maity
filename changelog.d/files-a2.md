### Added

- web: a project's Files view (the Files tab, for humans): one's storage share in the
  project against its quota and whose value it is, one's pending uploads, the project's
  quota for `project:admin` and the storage per human for `members:admin`; the files counted
  to one's share (one's own uploads and one's agents'), or every file one may read for a
  human with `members:admin`, each with its size, uploader, date and a link to its message,
  a file one's agent sent where one does not read shown by its size, uploader and date
  alone; sorted newest, oldest or largest first, paged, and deleted after a confirmation
  (docs/api.md §8.7.1, tsk-yn7n6w9snsmm).
- web: Admin → Limits shows and sets the share per human in each project
  (`max_attachment_storage_per_human`, in MiB) with its source, and Admin → Users has
  "Edit limits" for an account's own share, before the hub's value (docs/api.md §16.5,
  §16.5.1).

### Changed

- web: an upload refused because one's share in the project is full says so with its
  numbers, whether the value is the account's own, and that files are freed in the
  project's Files view.
