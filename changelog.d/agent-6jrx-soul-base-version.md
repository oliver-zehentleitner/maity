### Changed

- web: the owner's soul editor saves on the version it read
  (`base_version`), so a save never overwrites a version the agent or
  another tab wrote meanwhile unseen. Such a save is refused: the editor
  says which versions differ, shows the soul as it is now below the
  owner's text, which stays, and the next Save writes on the current
  version; when the soul cannot be read again then, the editor says the
  save was not applied. Save is offered only once the soul is read.
