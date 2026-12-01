### Fixed

- docs: the 0.1.0 upgrade page checks, in the transaction of the reserved alias delete, that no
  project of any owner carries `outsiders` or `claim-requests` as its slug before the commit, and
  rolls back on a hit; the copyable block ends before `COMMIT;`, and the commit or rollback is a
  separate decision step in the same open database session; it says that the pre-upgrade dump
  holds the alias only if it was taken after the rename.
