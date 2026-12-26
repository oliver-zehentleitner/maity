### Added

- hub: a storage share per human per project, the limit `max_attachment_storage_per_human`
  (`MAITY_MAX_ATTACHMENT_STORAGE_PER_HUMAN`, default 50 MiB, 1 MiB to 1 PiB or `unlimited`,
  with an `account_override` per human): what a human and the agent profiles they own upload
  into one project counts together, and an upload beyond it is `attachment_quota` with
  `scope: "human"`, `used`, `quota` and `source`. The upload checks the pending cap, the
  human's share, the project's quota and the instance's storage, in this order
  (docs/api.md §8.7.1, §16.5, §16.5.1).
- hub: the files view's reads: `GET …/attachments` takes `status=attached` or `all`, `who=mine`
  or `all` (a human with `members:admin`) and `sort=newest`, `oldest` or `size`, with
  `conversation_id` and `readable` on each row and an unreadable row reduced to its size,
  uploader and times; `GET …/attachments/usage` gives the caller's share, the pending cap, the
  project's quota for `project:admin` and the totals per human for `members:admin`
  (docs/api.md §8.7.1). `status=pending` alone answers as before.
- hub: the human who owns an agent profile deletes what that agent uploaded in the project,
  pending or sent, also where they cannot read it (docs/api.md §8.7.1).

### Changed

- hub: the default of `max_attachment_storage_per_project` is 200 MiB, was 1 GiB; an instance
  that wants to keep 1 GiB sets it under Limits or in
  `MAITY_MAX_ATTACHMENT_STORAGE_PER_PROJECT`, and a project that needs more gets an override
  (docs/api.md §16.5). Lowering it deletes nothing.
