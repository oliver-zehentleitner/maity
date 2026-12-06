### Changed

- hub: `maity-hub attachments copy-to-s3` copies a file only up to the size an
  upload may have (10 MiB). A larger file is not copied: its size is checked
  before it is read, it counts as failed (exit 1) and its key is logged.
