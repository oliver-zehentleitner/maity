### Changed

- hub: a lock per key counted by its callers is one helper
  (`keyed_locks.KeyedLocks`) for the named repositories' locks, the
  per-project read permits and the one-read-per-file flights; an idle
  project's permits now go with their last caller instead of at 1024
  projects. No answer changes.
