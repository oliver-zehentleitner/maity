### Fixed

- ci: so that `hub-postgresql` stops filling its PostgreSQL service's disk with the files the
  per-test `TRUNCATE` leaves behind ("could not create file"), the job turns off `fsync`,
  `synchronous_commit` and `full_page_writes` for its throwaway database and checkpoints every
  minute, checks each value, and prints the service's checkpoint lines and its disk and inode
  use at the end. `hub-load` is unchanged.
