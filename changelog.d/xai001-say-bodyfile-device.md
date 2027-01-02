### Changed

- cli: under a runner placement, reading a file without `MAITY_GIT_DEVICE` or
  `MAITY_GIT_INODE`, or with an invalid value, is refused with a message that
  says why reading a file needs them and how to recover; the same files are
  refused as before.
